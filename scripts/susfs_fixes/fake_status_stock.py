#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# file: scripts/susfs_fixes/fake_status_stock.py
#
# 2026-12-19 · access seqno 修复（app 侧 fake status 页归一为 stock 基线）
#
# 背景（K70 / 5.15.178 / SukiSU + SUSFS c1d1da42 实测）：
#   1) SUSFS 在 security/selinux/status.c 的 selinux_status_update_policyload()/
#      selinux_status_update_setenforce() 里加了对 KSU 域的短路分支：只写字段
#      就 return，跳过原生 seqlock 的 status->sequence++（真实页停在 sequence=0，
#      policyload 却随每次 policy load 递增；实测 0 / 8）。
#   2) SukiSU selinux_hide.c 的 initialize_fake_status() 只在 ksu_late_loaded
#      时才把 app 看到的 fake 页归一为 stock 值；内置加载（ksu_late_loaded=false）
#      直接 memcpy 真实页 -> app 读到 0 / N。
#   3) /sys/fs/selinux/access 由 my_write_access 返回 avd.seqno=1（stock）。
#      春秋对两者交叉比对（raw 写 access 取 avdSeqNo + status 页读数），命中
#      「access seqno / SELinux 状态通道不一致」。
#
# 修法：把 initialize_fake_status() 的 stock 归一化放宽到 CONFIG_KSU_SUSFS 常开
#   （<6.10: sequence=0, policyload=0；>=6.10: sequence=4, policyload=1；enforcing
#   非 1 时置 1）。只改 app 侧 fake 页，不碰真实页与 seqlock 语义（写路径直接改
#   sequence 已实测会导致卡米）。
#
# 用法（apply.sh 内、SUSFS 主补丁之后调用）：
#   python3 fake_status_stock.py <path/to/selinux_hide.c>
# 幂等：已带 fake_status_stock_v1 标记则跳过。
import os
import sys

MARK = "fake_status_stock_v1"

OLD = (
    "    memcpy(new_status, status, sizeof(*status));\n"
    "    if (ksu_late_loaded) {\n"
)
NEW = (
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


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "../KernelSU/kernel/feature/selinux_hide.c"
    if not os.path.isfile(path):
        print("[fake_status_stock] 找不到 %s，跳过（非 SukiSU 变体？）" % path)
        return 0
    with open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
        src = f.read()
    if MARK in src:
        print("[fake_status_stock] 已应用（%s 存在），跳过" % MARK)
        return 0
    n = src.count(OLD)
    if n != 1:
        print("[fake_status_stock] 锚点命中 %d 次（期望 1），上下文不符，未修改" % n)
        return 1
    src = src.replace(OLD, NEW, 1)
    with open(path, "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(src)
    print("[fake_status_stock] 已应用：initialize_fake_status() 在 CONFIG_KSU_SUSFS 下始终归一 stock 基线")
    return 0


if __name__ == "__main__":
    sys.exit(main())
