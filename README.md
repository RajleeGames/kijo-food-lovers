# KIJO FOOD LOVERS

Branch-based grocery POS. Local development:

    python -m pip install -r requirements.txt
    python manage.py migrate
    python manage.py createsuperuser
    python manage.py runserver

Production uses config.production with Gunicorn behind HTTPS Nginx.
Use a unique DJANGO_SECRET_KEY and set KIJO_DB_PATH, KIJO_MEDIA_ROOT
and QZ certificate paths via a server-only environment file.
Never commit databases, customer exports, secrets, virtualenvs or certificates.
See qz/README-QZ.txt for authorized QZ Tray certificates and terminal setup.
SMS defaults to test mode; configure the approved KIJO FOOD sender and
server-only Beem credentials before enabling live and running process_kijo_sms --watch.
Production database must be backed up regularly outside the repository.
