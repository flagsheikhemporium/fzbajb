---
name: Bug report
about: Something isn't working as expected
labels: bug
---

**What happened**
A clear description of the bug.

**To reproduce**
The exact call or CLI command, e.g.:

```python
scraper.get_metric("BTCUSDT", "aggregated_open_interest", resolution="1h", last=100)
```

**Expected vs actual**
What you expected, and what you got (paste the error / traceback if any).

**Environment**
- veloxyz-scraper version:
- Python version:
- OS:

**Note**
Because this reads velo.xyz's undocumented chart endpoints, some issues are caused by an
upstream change or rate-limit rather than the library. If you can, include the failing
`/api/m/range?...` URL.
