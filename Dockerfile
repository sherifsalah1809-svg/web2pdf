# Web2PDF — container image for deployment (e.g. Render, Fly.io, Railway).
#
# WeasyPrint needs native Pango/Cairo/GDK-Pixbuf libraries that a plain
# "python" buildpack usually won't have, so this builds them explicitly
# rather than relying on the host's Python runtime image.

# Pinned to bookworm explicitly: the floating "slim" tag can move to a
# newer Debian release whose package names differ (e.g. gdk-pixbuf's
# package was renamed), which breaks this apt-get list without warning.
FROM python:3.11-slim-bookworm

# Pango/Cairo/GDK-Pixbuf for WeasyPrint, plus DejaVu fonts (used by the
# generated PDFs) and shared-mime-info (content-type sniffing).
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpango-1.0-0 \
    libpangocairo-1.0-0 \
    libpangoft2-1.0-0 \
    libgdk-pixbuf-2.0-0 \
    libcairo2 \
    libffi8 \
    shared-mime-info \
    fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt gunicorn

COPY . .

ENV PYTHONUNBUFFERED=1
EXPOSE 10000

# Single worker: job state lives in an in-memory JobStore inside the
# process, so more than one worker would split jobs across stores that
# can't see each other. `--threads` lets one worker still serve several
# concurrent requests (the UI's polling) while a background job thread runs.
CMD ["sh", "-c", "gunicorn webapp.app:app --workers 1 --threads 4 --timeout 120 --bind 0.0.0.0:${PORT:-10000}"]
