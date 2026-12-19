#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# file: scripts/susfs_fixes/fake_status_stock.py
#
# 2026-12-19 · access seqno 修复（app 侧 fake status 页归一为 stock 基线）
#
# v3（2026-12-19 晚）：改成「不依赖内部实现」的写法。
#   run #37（cb5ae4df / Gitea 11-30 源码）实测：initialize_fake_status() 已变成薄壳
#       initialize_fake_status(void)
#       {
#           if (fake_status) return;
#           if (!ksu_prepare_fake_status_page())
#               fake_status = ksu_fake_status_page;
#       }
#   旧的 new_status / fake_status = new_page; 锚点全部消失。因此本版不再假设函数体
#   长什么样，而是：定位 initialize_fake_status() 的花括号区间 → 在该函数把
#   fake_status 赋值之后（或函数末尾）插入一段「对 fake_status 指向的页直接归一」的
#   代码。无论上游怎么重构内部，只要 initialize_fake_status 仍负责发布 fake 页就生效。
#
# 背景（K70 / 5.15.178 / SukiSU + SUSFS c1d1da42 实测）：
#   1) SUSFS 在 security/selinux/status.c 的 ksu-domain 分支里只写 policyload 就
#      return，跳过 seqlock 的 status->sequence++（真实页停在 sequence=0 /
#      policyload=N；实测 0 / 8）。
#   2) SukiSU selinux_hide.c 发布的 fake status 页直接拷贝真实页 → app 读到 0/N。
#   3) /sys/fs/selinux/access 由 my_write_access 返回 avd.seqno=1（stock）。
#      春秋 raw 写 access 取 avdSeqNo + 读 status 交叉比对 → 命中「access seqno」。
#
# 修法：只改 app 侧 fake 页（不碰真实页、不碰 seqlock 写路径 —— 直接改写路径
#   sequence 已实测会卡米）：
#       <6.10 : sequence=0, policyload=0
#       >=6.10: sequence=4, policyload=1
#       enforcing 非 1 时置 1
#
# 用法（apply.sh 内、SUSFS 主补丁之后调用）：
#   python3 fake_status_stock.py <path/to/selinux_hide.c>
# 幂等：已带 fake_status_stock_v1 标记则跳过。失败时打印函数体供定位。
import os
import re
import sys

MARK = "fake_status_stock_v1"

# 插入块：直接对 fake_status 指向的页归一，不引用上游局部变量
NORM = (
    "\n"
    "    /* fake_status_stock_v1 (2026-12-19): SUSFS 的 ksu-domain status.c 分支只写\n"
    "     * policyload、不推 seqlock 的 sequence（真实页停在 sequence=0 /\n"
    "     * policyload=N）。app 侧 fake 页一律给 stock 基线（<6.10: 0/0；\n"
    "     * >=6.10: 4/1），避免与 /sys/fs/selinux/access 的 avd.seqno=1 交叉命中。\n"
    "     * 只改这份私有副本，不碰真实 status 页与 seqlock 写路径。 */\n"
    "    if (fake_status) {\n"
    "        struct selinux_kernel_status *__fs_st = page_address(fake_status);\n"
    "        if (__fs_st) {\n"
    "#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 10, 0)\n"
    "            __fs_st->sequence = 4;\n"
    "            __fs_st->policyload = 1;\n"
    "#else\n"
    "            __fs_st->sequence = 0;\n"
    "            __fs_st->policyload = 0;\n"
    "#endif\n"
    "            if (!__fs_st->enforcing)\n"
    "                __fs_st->enforcing = 1;\n"
    "        }\n"
    "    }\n"
)


def find_func_span(src, name):
    """返回 (start_of_name, end_of_body_inclusive)"""
    m = re.search(r"\b" + name + r"\s*\([^)]*\)\s*\{", src)
    if not m:
        return None
    i = m.end() - 1
    depth = 0
    for j in range(i, len(src)):
        c = src[j]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return (m.start(), j)
    return None


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "../KernelSU/kernel/feature/selinux_hide.c"
    if not os.path.isfile(path):
        print("[fake_status_stock] 找不到 %s，跳过" % path)
        return 0
    with open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
        src = f.read()
    if MARK in src:
        print("[fake_status_stock] 已应用（%s 存在），跳过" % MARK)
        return 0

    span = find_func_span(src, "initialize_fake_status")
    if not span:
        print("[fake_status_stock] 未找到 initialize_fake_status() 函数定义，无法打补丁")
        return 1
    s, close = span
    body = src[s:close]

    # 优先级 1：函数里发布 fake 页的赋值语句之后插入
    assign = None
    for pat in (
        r"^[ \t]*fake_status[ \t]*=[ \t]*ksu_fake_status_page[ \t]*;[ \t]*$",
        r"^[ \t]*fake_status[ \t]*=[ \t]*new_page[ \t]*;[ \t]*$",
        r"^[ \t]*fake_status[ \t]*=[ \t]*[A-Za-z_][A-Za-z0-9_]*[ \t]*;[ \t]*$",
    ):
        m = re.search(pat, body, re.M)
        if m:
            assign = (s + m.end(), 0)
            break

    if assign:
        pos = assign[0]
        ins = NORM
        where = "after fake_status assignment"
    else:
        # 优先级 2：插到函数体末尾（闭合花括号之前）
        pos = close
        ins = NORM
        where = "before closing brace"

    src = src[:pos] + ins + src[pos:]
    with open(path, "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(src)
    print("[fake_status_stock] 已应用（%s）：initialize_fake_status() 发布的 fake 页归一为 stock 基线" % where)
    return 0


if __name__ == "__main__":
    sys.exit(main())
