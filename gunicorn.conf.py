# Read automatically by gunicorn from the working directory, so a plain
# `gunicorn main:app` or `gunicorn app:app` start command gets these settings.
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '10000')}"
workers = 1      # each worker loads its own spaCy model; one keeps memory predictable
threads = 4
timeout = 180    # large CSV/XLSX files can take a while
