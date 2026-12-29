name: Moinuflix Missing TMDb Fill

on:
  workflow_dispatch:
    inputs:
      store_root:
        description: "Store root folder"
        required: true
        default: "bin/store_v1"
      limit:
        description: "Max missing-poster items to call (0 = all)"
        required: true
        default: "100"
      dedupe_only:
        description: "1 = dedupe only, 0 = dedupe + TMDb fill"
        required: true
        default: "0"

permissions:
  contents: write

jobs:
  fill-missing-tmdb:
    runs-on: ubuntu-latest
    steps:
      - name: Checkout repo
        uses: actions/checkout@v4
        with:
          fetch-depth: 0

      - name: Setup Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: Run missing TMDb fill
        env:
          STORE_ROOT: "${{ inputs.store_root || 'bin/store_v1' }}"
          TMDB_KEY: "${{ secrets.TMDB_API_KEY }}"
          FANART_KEY: "${{ secrets.FANART_API_KEY }}"
          LIMIT: "${{ inputs.limit || '100' }}"
          DEDUPE_ONLY: "${{ inputs.dedupe_only || '0' }}"
        run: |
          set -euo pipefail
          python3 scraper/fill_missing_tmdb.py

      - name: Commit & push if changed
        run: |
          set -euo pipefail
          git config user.name "github-actions[bot]"
          git config user.email "41898282+github-actions[bot]@users.noreply.github.gov"
          git add bin/store_v1
          if git diff --staged --quiet; then
            echo "No metadata changes to commit."
            exit 0
          fi
          git commit -m "chore(store): fill missing tmdb metadata"
          git pull --rebase --autostash origin HEAD
          git push
