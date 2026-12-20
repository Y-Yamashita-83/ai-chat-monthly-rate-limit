"""アクセストークンを標準出力に出す。使い方: python scripts/get_token.py A|B"""
import sys

from common import get_token

if __name__ == "__main__":
    print(get_token(sys.argv[1]))
