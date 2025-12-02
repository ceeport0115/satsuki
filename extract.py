#!/usr/bin/env python3
"""
圧縮ファイル解凍ツール - Satsuki Extract
.zip, .tar.gz, .tgz, .tar.bz2, .tar, .7z に対応！
"""

import argparse
import os
import sys
import zipfile
import tarfile
from pathlib import Path

# 7z用のライブラリ（インストールされてない場合はNone）
try:
    import py7zr
    HAS_7Z = True
except ImportError:
    HAS_7Z = False


def extract_zip(file_path: str, output_dir: str) -> bool:
    """ZIPファイルを解凍する"""
    try:
        with zipfile.ZipFile(file_path, 'r') as zf:
            zf.extractall(output_dir)
        return True
    except zipfile.BadZipFile:
        print(f"エラー: {file_path} は正しいZIPファイルじゃないよ！")
        return False
    except Exception as e:
        print(f"エラー: ZIP解凍に失敗しちゃった... {e}")
        return False


def extract_tar(file_path: str, output_dir: str) -> bool:
    """TAR系ファイル（.tar, .tar.gz, .tgz, .tar.bz2）を解凍する"""
    try:
        with tarfile.open(file_path, 'r:*') as tf:
            tf.extractall(output_dir)
        return True
    except tarfile.TarError as e:
        print(f"エラー: TARファイルの解凍に失敗しちゃった... {e}")
        return False
    except Exception as e:
        print(f"エラー: 解凍中に問題が起きちゃった... {e}")
        return False


def extract_7z(file_path: str, output_dir: str) -> bool:
    """7zファイルを解凍する"""
    if not HAS_7Z:
        print("エラー: 7zを解凍するには py7zr が必要だよ！")
        print("  → pip install py7zr でインストールしてね！")
        return False

    try:
        with py7zr.SevenZipFile(file_path, mode='r') as sz:
            sz.extractall(path=output_dir)
        return True
    except Exception as e:
        print(f"エラー: 7z解凍に失敗しちゃった... {e}")
        return False


def get_extractor(file_path: str):
    """ファイル拡張子から適切な解凍関数を返す"""
    lower_path = file_path.lower()

    if lower_path.endswith('.zip'):
        return extract_zip
    elif lower_path.endswith(('.tar.gz', '.tgz')):
        return extract_tar
    elif lower_path.endswith('.tar.bz2'):
        return extract_tar
    elif lower_path.endswith('.tar'):
        return extract_tar
    elif lower_path.endswith('.7z'):
        return extract_7z
    else:
        return None


def extract(file_path: str, output_dir: str = None) -> bool:
    """
    圧縮ファイルを解凍するメイン関数

    Args:
        file_path: 解凍したいファイルのパス
        output_dir: 解凍先ディレクトリ（省略時はカレントディレクトリ）

    Returns:
        成功したらTrue、失敗したらFalse
    """
    # ファイルの存在チェック
    if not os.path.exists(file_path):
        print(f"エラー: ファイルが見つからないよ！ → {file_path}")
        return False

    # 出力先ディレクトリの設定
    if output_dir is None:
        output_dir = os.getcwd()

    # 出力先ディレクトリがなければ作成
    Path(output_dir).mkdir(parents=True, exist_ok=True)

    # 適切な解凍関数を取得
    extractor = get_extractor(file_path)

    if extractor is None:
        print(f"エラー: 対応してない形式だよ！ → {file_path}")
        print("対応形式: .zip, .tar.gz, .tgz, .tar.bz2, .tar, .7z")
        return False

    # 解凍実行！
    print(f"解凍中... {file_path}")
    success = extractor(file_path, output_dir)

    if success:
        print(f"完了！ → {output_dir}")

    return success


def main():
    """コマンドライン用のエントリーポイント"""
    parser = argparse.ArgumentParser(
        description='圧縮ファイル解凍ツール - Satsuki Extract',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='''
対応形式:
  .zip      - ZIPファイル
  .tar.gz   - gzip圧縮されたtarアーカイブ
  .tgz      - gzip圧縮されたtarアーカイブ（短縮形）
  .tar.bz2  - bzip2圧縮されたtarアーカイブ
  .tar      - tarアーカイブ
  .7z       - 7-Zipファイル（py7zrが必要）

使用例:
  python extract.py archive.zip
  python extract.py archive.tar.gz -o ./output
  python extract.py file1.zip file2.7z file3.tar.gz
        '''
    )

    parser.add_argument(
        'files',
        nargs='+',
        help='解凍したいファイル（複数指定OK！）'
    )

    parser.add_argument(
        '-o', '--output',
        default=None,
        help='解凍先ディレクトリ（省略時はカレントディレクトリ）'
    )

    args = parser.parse_args()

    # 全ファイルを順番に解凍
    success_count = 0
    fail_count = 0

    for file_path in args.files:
        print(f"\n{'='*50}")
        if extract(file_path, args.output):
            success_count += 1
        else:
            fail_count += 1

    # 結果サマリー
    print(f"\n{'='*50}")
    print(f"完了！ 成功: {success_count}件 / 失敗: {fail_count}件")

    # 失敗があれば終了コード1で終了
    sys.exit(0 if fail_count == 0 else 1)


if __name__ == '__main__':
    main()
