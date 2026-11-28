import argparse
import sqlite3
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    from app.ingestion import IngestionError, ingest_directory

    parser = argparse.ArgumentParser(description="Extract PDFs into the Mo document store and export a reusable corpus.")
    parser.add_argument("--input", required=True, type=Path, help="Directory of PDFs to scan recursively")
    parser.add_argument("--output", required=True, type=Path, help="Directory for JSON and text exports")
    parser.add_argument("--data-dir", required=True, type=Path, help="Mo data directory")
    args = parser.parse_args(argv)
    try:
        corpus = ingest_directory(args.input, args.output, args.data_dir)
    except IngestionError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error):
        print("The input, data or export directory could not be read or written.", file=sys.stderr)
        return 1

    completed = 0
    for report in corpus["files"]:
        filename = report["input_path"]
        if report["status"] == "failed":
            print(f"Failed {filename!r} ({report['error']})", file=sys.stderr)
            continue
        quality = report["quality"]
        print(f"Extracted {filename!r} ({quality['readable_pages']}/{quality['page_count']} readable pages, "
              f"{len(quality['pages_requiring_review'])} for review, {len(quality['pages_requiring_ocr'])} for OCR)")
        completed += 1
    print(f"Extracted {completed}/{len(corpus['files'])} input PDFs into {len(corpus['documents'])} unique documents.")
    return 0 if completed == len(corpus["files"]) else 1


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    raise SystemExit(main())
