#!/usr/bin/env python3
"""皐月壓縮管理員 • Satsuki Extract 的相容命令列入口。"""
import argparse
import os
import sys
import engine


def extract(file_path: str, output_dir: str = None, encoding="auto", nested=False) -> bool:
    try:
        dest = engine.extract(file_path, output_dir or os.getcwd(), encoding=encoding, nested=nested)
        print(f"已解壓縮至 {dest}")
        return True
    except Exception as error:
        print(f"無法解壓縮 {file_path} • {error}", file=sys.stderr)
        return False


def main():
    parser = argparse.ArgumentParser(description="皐月解壓縮工具")
    parser.add_argument("files", nargs="+", help="可同時指定多個壓縮檔")
    parser.add_argument("-o", "--output", help="輸出位置，每一包各自建立資料夾")
    parser.add_argument("--encoding", choices=["auto","utf-8","cp932","big5","cp437"], default="auto")
    parser.add_argument("--nested", action="store_true", help="整理內層壓縮檔")
    args = parser.parse_args()
    success_count = 0
    fail_count = 0

    for file_path in args.files:
        print(f"\n{'='*50}")
        if extract(file_path, args.output, args.encoding, args.nested):
            success_count += 1
        else:
            fail_count += 1

    print(f"完成 {success_count} 件，失敗 {fail_count} 件")
    sys.exit(0 if fail_count == 0 else 1)


if __name__ == '__main__':
    main()
