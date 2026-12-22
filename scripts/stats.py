name: update-stats

# تحديث الإحصائيات والكلمات المفتاحية كل 3 ساعات
on:
  schedule:
    - cron: "30 */3 * * *"
  workflow_dispatch:

concurrency:
  group: stats
  cancel-in-progress: false

permissions:
  contents: write

jobs:
  stats:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
          cache: pip
      - run: pip install -r requirements.txt
      - name: Stats
        working-directory: scripts
        env:
          YT_CLIENT_ID: ${{ secrets.YT_CLIENT_ID }}
          YT_CLIENT_SECRET: ${{ secrets.YT_CLIENT_SECRET }}
          YT_REFRESH_TOKEN: ${{ secrets.YT_REFRESH_TOKEN }}
        run: python stats.py
      - name: Keywords
        working-directory: scripts
        env:
          YT_API_KEY: ${{ secrets.YT_API_KEY }}
          REGION: EG
        run: python keywords.py
      - name: Commit
        run: |
          git config user.name "stories-bot"
          git config user.email "bot@users.noreply.github.com"
          git add docs/data
          git diff --cached --quiet || git commit -m "update stats"
          for i in 1 2 3; do git pull --rebase && git push && exit 0; sleep 10; done
          exit 1
