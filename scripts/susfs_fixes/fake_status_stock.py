#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# file: scripts/susfs_fixes/fake_status_stock.py
#
# 2026-12-19 · access seqno 修复（app 侧 fake status 页归一为 stock 基线）
#
# 背景（K70 / 5.15.178 / SukiSU builtin + SUSFS c1d1da42 实测）：
#   1) SUSFS 在 security/selinux/status.c 的 selinux_status_update_policyload()/
#      selinux_status_update_setenforce() 里加了对 KSU 域的短路分支：只写字段
#      就 return，跳过原生 seqlock 的 status->sequence++（真实页停在 sequence=0，
#      policyload 却随每次 policy load 递增；实测 0 / 8）。
#   2) SukiSU selinux_hide.c 的 initialize_fake_status() 直接 memcpy 真实页
#      （main 分支只在 ksu_late_loaded 时才归一）。app 读 /sys/fs/selinux/status
#      拿到 0 / N。
#   3) /sys/fs/selinux/access 由 my_write_access 返回 avd.seqno=1（stock）。
#      春秋对两者交叉比对（raw 写 access 取 avdSeqNo + status 页读数），命中
#      「access seqno / SELinux 状态通道不一致」。
#
# 修法：在 initialize_fake_status() 的 memcpy 之后，把 app 侧 fake 页归一为
#   stock 基线（<6.10: sequence=0, policyload=0；>=6.10: sequence=4,
#   policyload=1；enforcing 非 1 时置 1）。只改 app 侧 fake 页，不碰真实页与
#   seqlock 语义（写路径直接改 sequence 已实测会导致卡米）。
#
# 用法（apply.sh 内、SUSFS 主补丁之后调用）：
#   python3 fake_status_stock.py <path/to/selinux_hide.c>
# 兼容两套上游写法：
#   - builtin 分支：memcpy 后直接 fake_status = new_page;（无归一化块）
#   - main/Ultra 分支：memcpy 后是 if (ksu_late_loaded) { ...归一化块... }
# 幂等：已带 fake_status_stock_v1 标记则跳过。
import os
import sys

MARK = "fake_status_stock_v1"

# ---- 写法 A：main 分支（带 ksu_late_loaded 归一化块） ----
OLD_MAIN = (
    "    memcpy(new_status, status, sizeof(*status));\n"
    "    if (ksu_late_loaded) {\n"
)
NEW_MAIN = (
    "    memcpy(new_status, status, sizeof(*status));\n"
    "#ifdef CONFIG_KSU_SUSFS\n"
    "    /* fake_status_stock_v1 (2026-12-19): SUSFS 的 ksu-domain status.c 分支\n"
    "     * 只写 policyload 不推 sequence（真实页停在 sequence=0 / policyload=N）。\n"
    "     * 无论是否 late-load，app 侧 fake 页一律给 stock 基线（<6.10: 0/0；\n"
    "     * >=6.10: 4/1），避免与 /sys/fs/selinux/access 的 avd.seqno=1 交叉命中。\n"
    "     */\n"
    "    {\n"
    "#else\n"
    "    if (ksu_late_loaded) {\n"
    "#endif\n"
)

# ---- 写法 B：builtin 分支（没有归一化块） ----
OLD_BUILTIN = (
    "    memcpy(new_status, status, sizeof(*status));\n"
    "\n"
    "    fake_status = new_page;"
)
NEW_BUILTIN = (
    "    memcpy(new_status, status, sizeof(*status));\n"
    "    /* fake_status_stock_v1 (2026-12-19): SUSFS 的 ksu-domain status.c 分支\n"
    "     * 只写 policyload 不推 sequence（真实页停在 sequence=0 / policyload=N）。\n"
    "     * app 侧 fake 页一律给 stock 基线（<6.10: 0/0；>=6.10: 4/1），\n"
    "     * 避免与 /sys/fs/selinux/access 的 avd.seqno=1 交叉命中。\n"
    "     */\n"
    "#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 10, 0)\n"
    "    new_status->sequence = 4;\n"
    "    new_status->policyload = 1;\n"
    "#else\n"
    "    new_status->sequence = 0;\n"
    "    new_status->policyload = 0;\n"
    "#endif\n"
    "    if (!new_status->enforcing)\n"
    "        new_status->enforcing = 1;\n"
    "\n"
    "    fake_status = new_page;"
)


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

    if src.count(OLD_MAIN) == 1:
        src = src.replace(OLD_MAIN, NEW_MAIN, 1)
    elif src.count(OLD_BUILTIN) == 1:
        src = src.replace(OLD_BUILTIN, NEW_BUILTIN, 1)
    else:
        print("[fake_status_stock] 两种锚点都没命中（main=%d, builtin=%d），上下文不符，未修改"
              % (src.count(OLD_MAIN), src.count(OLD_BUILTIN)))
        return 1

    with open(path, "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(src)
    print("[fake_status_stock] 已应用：initialize_fake_status() 输出 stock 基线（sequence=0/policyload=0 <6.10）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
