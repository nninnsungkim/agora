"""Build an offline reviewer from existing authored-text reports. No API calls."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.human_review import review_package, write_review_html, write_review_markdown


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, nargs='+', required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--markdown-out', type=Path)
    args = parser.parse_args()
    package = review_package(args.input)
    write_review_html(package, args.out)
    if args.markdown_out:
        write_review_markdown(package, args.markdown_out)
    print(f"기록된 판단 {len(package['rows'])}건 준비 · 이 검토 파일의 사람 평가 0건 · 생성 시 API 호출 0회")
    print(args.out.resolve())


if __name__ == '__main__':
    main()
