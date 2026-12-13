# Read automatically by gunicorn from the working directory, so a plain
# `gunicorn main:app` or `gunicorn app:app` start command gets these settings.
# Tuned for Render's free plan: 512 MB RAM and a small CPU share.
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '10000')}"
workers = 1      # each worker loads its own spaCy model; a second one would not fit in 512 MB
threads = 2
timeout = 300    # loading the model on a slow free instance, and large CSV/XLSX files, take time
