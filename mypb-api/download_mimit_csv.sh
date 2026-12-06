#!/usr/bin/env bash
set -euo pipefail

print_help() {
    cat <<EOF
Usage: $(basename "$0") [dest_dir]

Download MIMIT fuel price CSV files into dest_dir.
Exits with an error, leaving the previous files in place, when a download
fails or the file is not a MIMIT CSV (first line "Estrazione del ...").

Arguments:
  dest_dir     Destination directory for downloaded files (default: source-files)

Options:
  -h, --help   Show this help and exit

Examples:
  $(basename "$0")
  $(basename "$0") ./source-files
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
    print_help
    exit 0
fi

DEST_DIR="${1:-source-files}"
mkdir -p "$DEST_DIR"

FILES=(
  "https://www.mimit.gov.it/images/exportCSV/prezzo_alle_8.csv"
  "https://www.mimit.gov.it/images/exportCSV/anagrafica_impianti_attivi.csv"
)

for url in "${FILES[@]}"; do
  filename=$(basename "$url")
  tmp="$DEST_DIR/$filename.part"
  echo "Downloading $filename..."
  # -f: an HTTP error fails the script instead of saving the error page as
  # the CSV; download to .part and replace the file only once it checks out,
  # so a failed download leaves the previous file in place
  if ! curl -fsSL --retry 3 --retry-delay 10 -o "$tmp" "$url"; then
    rm -f "$tmp"
    echo "Error: download of $url failed" >&2
    exit 1
  fi
  first_line=$(head -c 100 "$tmp" | tr -d "\r" | tr "\n" " ")
  if [[ "$first_line" != "Estrazione del"* ]]; then
    rm -f "$tmp"
    echo "Error: $filename is not a MIMIT CSV (first line: '$first_line')" >&2
    exit 1
  fi
  mv "$tmp" "$DEST_DIR/$filename"
done

echo "Done. Files in $DEST_DIR/"
