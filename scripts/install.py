#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把本仓库的两个插件装进一个 DSH profile。

用法：
    python install.py                       # 装到 ~/.dsh/profiles/desktop
    python install.py --profile <dir>       # 指定 profile 目录
    python install.py --only mem-recall     # 只装一个

做四件事，每一步都会打印，改前先备份 profile/package.json：
  1. 把 plugins/* 复制到 <profile>/node_modules/
  2. 在 package.json 的 dependencies 里补 link: 指向同一份
  3. 把插件名加进 dsh.profile.bundles
  4. 打印下一步（重启 DSH）与验证方法

只改 JSON，不动用户在 bundles 里的其它条目；重复运行是幂等的。
"""
import argparse
import json
import os
import shutil
import sys

PLUGINS = {
    "dsh-mem-recall": "dsh-mem-recall",
    "dsh-live-memory": "dsh-live-memory",
}
ALIASES = {"mem-recall": "dsh-mem-recall", "live-memory": "dsh-live-memory"}


def load(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def save(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def main():
    home = os.environ.get("DSH_HOME") or os.path.join(os.path.expanduser("~"), ".dsh")
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default=os.path.join(home, "profiles", "desktop"))
    ap.add_argument("--only", action="append", choices=sorted(ALIASES), help="只装指定插件")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    profile = os.path.abspath(args.profile)
    pkg_path = os.path.join(profile, "package.json")
    if not os.path.isfile(pkg_path):
        sys.exit("找不到 %s —— 先用 DSH 打开过这个 profile 再装。" % pkg_path)

    repo = os.path.dirname(os.path.abspath(__file__))
    wanted = [ALIASES[a] for a in args.only] if args.only else list(PLUGINS)

    pkg = load(pkg_path)
    deps = pkg.setdefault("dependencies", {})
    dsh = pkg.setdefault("dsh", {})
    profile_section = dsh.setdefault("profile", {})
    bundles = profile_section.setdefault("bundles", [])

    node_modules = os.path.join(profile, "node_modules")
    os.makedirs(node_modules, exist_ok=True)

    for name in wanted:
        src = os.path.join(repo, "plugins", name)
        dst = os.path.join(node_modules, name)
        if not os.path.isdir(src):
            sys.exit("仓库里没有 plugins/%s" % name)
        print("复制 %s -> %s" % (name, dst))
        if not args.dry_run:
            if os.path.isdir(dst):
                shutil.rmtree(dst)
            shutil.copytree(src, dst, ignore=shutil.ignore_patterns("node_modules", "data"))
        deps[name] = "link:" + dst.replace("\\", "/")
        if name not in bundles:
            bundles.append(name)
            print("bundles += %s" % name)
        else:
            print("bundles 已有 %s" % name)

    if args.dry_run:
        print("\n[dry-run] 未写入。")
        return

    backup = pkg_path + ".bak-install"
    if not os.path.exists(backup):
        shutil.copyfile(pkg_path, backup)
        print("备份 -> %s" % backup)
    save(pkg_path, pkg)

    print("\n装好了。下一步：")
    print("  1. 重启 DSH（桌面版直接关掉重开）。")
    print("  2. 验证 mem-recall：日志里每轮一行 hits=N")
    print("     Windows: %%TEMP%%\\dsh-mem-recall.log   Linux/mac: /tmp/dsh-mem-recall.log")
    print("  3. 验证 live-memory：%s 末尾出现当前会话的行" % os.path.join(home, "shared", "live"))
    print("\n回滚：把 %s 拷回 %s，再重启。" % (backup, pkg_path))


if __name__ == "__main__":
    main()
