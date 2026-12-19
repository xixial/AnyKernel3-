#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# file: scripts/susfs_fixes/fake_status_stock.py
#
# 2026-12-19 · access seqno 修复（app 侧 fake status 页归一为 stock 基线）
# v2 (2026-12-19 晚)：改为函数级定位（brace 匹配 initialize_fake_status），
#   不再依赖 main/builtin 的固定锚点文本 —— 上游 Gitea 11-30 源码与旧 GitHub
#   镜像（11-17）排版/内容有差异，固定锚点会 miss（#36 构建即因此失败）。
#
# 背景（K70 / 5.15.178 / SukiSU + SUSFS c1d1da42 实测）：
#   1) SUSFS 在 security/selinux/status.c 的 selinux_status_update_policyload()/
#      selinux_status_update_setenforce() 里加了对 KSU 域的短路分支：只写字段
#      就 return，跳过原生 seqlock 的 status->sequence++（真实页停在 sequence=0，
#      policyload 却随每次 policy load 递增；实测 0 / 8）。
#   2) SukiSU selinux_hide.c 的 initialize_fake_status() 直接 memcpy 真实页，
#      app 读 /sys/fs/selinux/status 拿到 0 / N。
#   3) /sys/fs/selinux/access 由 my_write_access 返回 avd.seqno=1（stock）。
#      春秋对两者交叉比对（raw 写 access 取 avdSeqNo + status 页读数），命中
#      「access seqno / SELinux 状态通道不一致」。
#
# 修法：在 initialize_fake_status() 内、把 fake_status 页发布出去之前（即
#   `fake_status = new_page;` 之前）插入无条件归一化：<6.10 → sequence=0,
#   policyload=0；>=6.10 → sequence=4, policyload=1；enforcing 非 1 置 1。
#   放在已有 `if (ksu_late_loaded)` 块之后也无妨（同样的 stock 值覆盖一遍）。
#   只改 app 侧 fake 页，不碰真实页与 seqlock 语义。
#
# 用法（apply.sh 内、SUSFS 主补丁之后调用）：
#   python3 fake_status_stock.py <path/to/selinux_hide.c>
# 幂等：已带 fake_status_stock_v1 标记则跳过。
# 失败时打印 initialize_fake_status 函数体片段（供下一次构建日志直接定位）。
import os
import re
import sys

MARK = "fake_status_stock_v1"

NORM = (
    "    /* fake_status_stock_v1 (2026-12-19): SUSFS 的 ksu-domain status.c 分支只写\n"
    "     * policyload 不推 sequence（真实页停在 sequence=0 / policyload=N）。app 侧\n"
    "     * fake 页一律给 stock 基线（<6.10: 0/0；>=6.10: 4/1），避免与\n"
    "     * /sys/fs/selinux/access 的 avd.seqno=1 交叉命中。 */\n"
    "#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 10, 0)\n"
    "    new_status->sequence = 4;\n"
    "    new_status->policyload = 1;\n"
    "#else\n"
    "    new_status->sequence = 0;\n"
    "    new_status->policyload = 0;\n"
    "#endif\n"
    "    if (!new_status->enforcing)\n"
    "        new_status->enforcing = 1;\n"
)


def find_func_span(src, name):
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
                return (m.start(), j + 1)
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
    s, e = span
    body = src[s:e]

    mt = re.search(r"^[ \t]*fake_status[ \t]*=[ \t]*new_page[ \t]*;[ \t]*$", body, re.M)
    if mt:
        pos = s + mt.start()
        ins = NORM
    else:
        m2 = re.search(r"^[ \t]*memcpy\s*\([^\n]*new_status[^\n]*\)\s*;[ \t]*$", body, re.M)
        if not m2:
            print("[fake_status_stock] initialize_fake_status 内未找到插入锚点，函数体如下：")
            print(body[:4000])
            return 1
        pos = s + m2.end() + 1
        ins = "\n" + NORM

    src = src[:pos] + ins + src[pos:]
    with open(path, "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(src)
    print("[fake_status_stock] 已应用：initialize_fake_status() 输出 stock 基线（sequence=0/policyload=0 <6.10）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
