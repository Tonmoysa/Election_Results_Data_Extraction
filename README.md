# Election Results Data Extraction

Python tool that downloads **center-wise** national parliament election results from the Bangladesh Election Commission results portal and writes **one Excel workbook per constituency** (seat).

## Data source

- Default base URL: `http://103.183.38.66:81/`
- The script uses the same public HTTP endpoints the website uses (JSON for filters, HTML for tables and per-center candidate breakdowns).

## What gets exported

Each `.xlsx` file contains:

1. **Fixed columns** (headers match the portal; conceptually: district, constituency, center number, polling center name, valid votes, invalid votes, absent voters, total registered voters).
2. **Dynamic candidate columns**: one column per candidate for that seat, titled `Name (Symbol)`.
3. **Total column** (last column; header is the Bengali word for “total” in the exported file): per row,  
   **valid votes + invalid votes + absent voters + total registered voters**  
   (not the sum of candidate votes).
4. A final **summary row** (“grand total” label in the polling-center-name column in the export): sums of the numeric columns, **center-number column** = count of centers, and the **total column** = sum of those four vote-related fields across all centers.

## Requirements

- Python 3.10+ recommended
- Dependencies: see `requirements.txt` (`requests`, `beautifulsoup4`, `pandas`, `openpyxl`)

## Installation

```bash
pip install -r requirements.txt
```

## Usage

```bash
# Default: district name contains "Cox's Bazar" (Bengali spelling on the portal) — all seats under that district
python extract_results.py --output-dir output

# Another district: pass a substring that appears in the portal’s district name (often the local script)
python extract_results.py --zilla "<district substring>" --output-dir output_other

# All districts — one file per constituency nationwide (~300 files; long run, many HTTP requests)
python extract_results.py --all-seats --output-dir output_national

# Optional flags
python extract_results.py --help
```

| Option | Description |
|--------|-------------|
| `--base` | Portal base URL (default: `http://103.183.38.66:81`) |
| `--output-dir` | Folder for Excel files (default: `output`) |
| `--zilla` | District substring; ignored if `--all-seats` |
| `--all-seats` | Export every constituency in every district |
| `--election-name-contains` | Force election selection by matching a substring of the election name |
| `--workers` | Parallel requests per seat for center details (default: 12) |
| `--timeout` | HTTP timeout in seconds (default: 120) |

## How it works

1. Resolves the target **national election** (prefers schedules whose name includes the main 2026 national poll).
2. Lists **zillas** (districts) and, per job, **constituencies**.
3. Fetches the **center-wise** results HTML for each constituency.
4. For **each polling center**, fetches **candidate vote** HTML in parallel (`ThreadPoolExecutor`).
5. Builds a `pandas` `DataFrame` and saves with `openpyxl`.

## Console encoding (Windows)

If **Unicode** log lines look wrong in older terminals, use **Windows Terminal** or set:

```bash
set PYTHONIOENCODING=utf-8
```

The script tries to reconfigure `stdout`/`stderr` to UTF-8 where supported.


