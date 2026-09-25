#!/usr/bin/env bash
set -e

echo "=== Calculating Code Coverage for WMariaDB ==="
PYTHONPATH=src pytest --cov=wmariadb --cov-report=term-missing --cov-report=html test/unit/
echo "=== Coverage Report Generated in htmlcov/index.html ==="
