# PlayTrace

PlayTrace is a Django platform for game discovery, creators, communities, parties, events, streaming, shorts, social features, and payments.

## Requirements

- Python 3.12 or later
- PostgreSQL for production
- Redis for production Channels and optional Celery
- FFmpeg and FFprobe for shorts processing

## Local setup

```powershell
cd PlayTrace
py -3.12 -m venv .venv
.\\.venv\\Scripts\\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
copy .env.example .env
python manage.py migrate
python manage.py runserver
```

For an existing database, set `DATABASE_URL` explicitly. Development defaults to `db.sqlite3`.

## Configuration

Copy `.env.example` to `.env` and configure the required values. Never commit `.env`, credentials, database files, uploads, or virtual environments.

Key settings include:

- `DJANGO_SECRET_KEY`
- `DJANGO_DEBUG`
- `DJANGO_ALLOWED_HOSTS`
- `DATABASE_URL`
- `REDIS_URL`
- `RAZORPAY_TEST_MODE`, `RAZORPAY_KEY_ID`, and `RAZORPAY_KEY_SECRET`
- `EMAIL_HOST`, `EMAIL_HOST_USER`, and `EMAIL_HOST_PASSWORD`
- Optional S3 and MediaMTX settings

Production requires PostgreSQL, Redis, `DJANGO_SECRET_KEY`, and `DJANGO_ALLOWED_HOSTS`.

## Validation

```powershell
python manage.py check
python manage.py test
```
