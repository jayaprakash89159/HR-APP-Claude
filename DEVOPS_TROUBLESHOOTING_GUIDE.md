# DevOps Troubleshooting Guide for WorkSphere HR

This guide explains common troubleshooting steps for this Django + Postgres + Redis + Celery + Nginx application and shows how to write a production-ready Dockerfile and docker-compose configuration.

---

## 1. Application Overview

This application uses:

- Django web application
- PostgreSQL database
- Redis for Celery broker/result backend
- Celery worker and beat
- Flower for celery monitoring
- Nginx as reverse proxy
- Docker for containerization

The main DevOps concerns are:

- container startup order
- database readiness
- Redis connectivity
- celery worker health
- Nginx upstream readiness
- static/media file serving
- permission and volume issues
- deployment stability

---

## 2. Step-by-Step Troubleshooting Flow

### Step 1: Check whether all containers are running

Run:

```bash
docker compose ps
```

Look for:

- `postgres` healthy
- `redis` healthy
- `django` healthy
- `nginx` started
- `celery` and `celery-beat` started

If a container is restarting or unhealthy, investigate logs immediately.

### Step 2: Check logs for the failing service

```bash
docker compose logs -f django
docker compose logs -f postgres
docker compose logs -f redis
docker compose logs -f celery
docker compose logs -f nginx
```

Useful signs:

- database connection refused
- redis connection error
- timeout while migrating DB
- gunicorn failed to boot
- Nginx upstream connection refused

### Step 3: Verify service health endpoints

For Django:

```bash
curl -f http://localhost:8000/health/
```

For Nginx:

```bash
curl -I http://localhost/
```

If `/health/` fails, the app is not ready to accept traffic.

### Step 4: Confirm environment variables

Check for mismatched values like:

- wrong DB host
- wrong password
- wrong Redis URL
- wrong Celery broker URL
- missing `SECRET_KEY`
- missing `ALLOWED_HOSTS`

### Step 5: Validate database readiness

```bash
docker compose exec postgres pg_isready -U worksphere -d worksphere_hr
```

If Postgres is not ready:

- wait for healthcheck
- ensure entrypoint script is correct
- check volume permissions

### Step 6: Validate Redis readiness

```bash
docker compose exec redis redis-cli -a worksphere123 ping
```

Expected output:

```bash
PONG
```

### Step 7: Check migrations and Django boot sequence

Run:

```bash
docker compose exec django python manage.py migrate
```

If migrations fail, review:

- DB connection
- schema permission
- missing env values
- debug mode issues

### Step 8: Check worker and beat startup issues

```bash
docker compose logs -f celery
docker compose logs -f celery-beat
```

Common causes:

- Redis unavailable
- database not migrated yet
- missing `django_celery_beat` table
- worker crash due to import errors

### Step 9: Check Nginx upstream configuration

This application had a classic issue:

- Nginx started too early
- Django was still booting
- Nginx proxied to `django:8000` before Django was healthy
- result: startup page / upstream 502 or 503

The fix is to wait for Django health before starting Nginx:

```yaml
depends_on:
  django:
    condition: service_healthy
```

This is the correct DevOps pattern for multi-container applications.

### Step 10: Check static and media volumes

```bash
docker compose exec django ls -l /app/staticfiles
docker compose exec django ls -l /app/media
```

If files are missing:

```bash
docker compose exec django python manage.py collectstatic --noinput
```

---

## 3. Common Troubleshooting Scenarios

### 3.1 Application shows “WorkSphere HR is starting up...”

This usually means:

- Django is still starting
- Nginx is proxying too early
- upstream connection refused

Troubleshooting:

```bash
docker compose ps
docker compose logs -f django
docker compose logs -f nginx
```

Fix:

- add healthcheck to Django
- use `depends_on` with `service_healthy`
- rebuild and restart

### 3.2 Database connection errors

Symptoms:

- `OperationalError: connection refused`
- `could not connect to server`

Check:

```bash
docker compose exec postgres env
```

Then confirm DB credentials in Django environment variables match the database service settings.

### 3.3 Redis connection errors

Symptoms:

- Celery worker not starting
- tasks stuck in queue
- broker connection error

Check:

```bash
docker compose exec redis redis-cli -a worksphere123 ping
```

If it fails, confirm:

- password is correct
- `REDIS_URL` matches Redis service
- Celery config is correct

### 3.4 Celery worker not processing tasks

Check:

```bash
docker compose logs -f celery
```

Possible problems:

- Redis not reachable
- Django app not ready
- database migrations not finished
- import errors in tasks

### 3.5 Nginx 502/503 errors

This usually indicates:

- upstream service is down
- Gunicorn not running
- Django not healthy

Check:

```bash
docker compose logs -f nginx
docker compose logs -f django
```

### 3.6 Static files not loading

Run:

```bash
docker compose exec django python manage.py collectstatic --noinput
```

Confirm mounted volumes exist and Nginx is configured to serve them.

### 3.7 Permission denied errors

Common in Docker volumes.

Check:

```bash
docker compose exec django id
ls -ld /app
ls -ld /app/media
ls -ld /app/staticfiles
```

Ensure the container user has permission to write files.

### 3.8 Port conflict issues

If `localhost:80` or `5432` is already used, Docker will fail to start a service.

Check:

```bash
netstat -ano | findstr :80
netstat -ano | findstr :5432
```

Then modify the port mappings or stop the conflicting process.

---

## 4. Health Checks and Readiness Patterns

A production-ready app should use health checks for all critical services.

### Good health check pattern

```yaml
healthcheck:
  test: ["CMD-SHELL", "curl -fsS http://localhost:8000/health/ >/dev/null || exit 1"]
  interval: 10s
  timeout: 5s
  retries: 12
  start_period: 30s
```

Health checks help with:

- safe startup ordering
- better failure detection
- proper load balancing behavior
- reduced downtime

---

## 5. Dockerfile: How to Write It

A Dockerfile is the recipe for building the application image.

### Example for this Django app

```dockerfile
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    netcat-openbsd \
    curl \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd -r worksphere && useradd -r -g worksphere worksphere

WORKDIR /app

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY . .

RUN mkdir -p /app/media /app/staticfiles /app/logs && \
    chown -R worksphere:worksphere /app

RUN chmod +x /app/scripts/wait_for_migrations.py

USER worksphere

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD curl -f http://localhost:8000/health/ || exit 1

CMD ["gunicorn", "worksphere.wsgi:application", "--config", "gunicorn.conf.py"]
```

### Why this Dockerfile is correct

- `FROM python:3.12-slim` keeps the image lightweight
- OS packages like `libpq-dev` are needed for PostgreSQL driver support
- `WORKDIR /app` creates a fixed working directory
- `COPY requirements.txt` and `pip install` improve build caching
- `USER worksphere` avoids running the app as root
- `EXPOSE 8000` documents the port
- `HEALTHCHECK` verifies the app is responsive
- `CMD` starts Gunicorn with correct Django app entrypoint

---

## 6. Docker Compose: How to Write It

Docker Compose defines multiple services and their relationships.

### Example for this app

```yaml
services:
  postgres:
    image: postgres:16-alpine
    environment:
      POSTGRES_DB: worksphere_hr
      POSTGRES_USER: worksphere
      POSTGRES_PASSWORD: worksphere123
    volumes:
      - postgres_data:/var/lib/postgresql/data
    ports:
      - "5432:5432"
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U worksphere -d worksphere_hr"]
      interval: 10s
      timeout: 5s
      retries: 10

  redis:
    image: redis:7-alpine
    command: >
      redis-server
      --requirepass worksphere123
    ports:
      - "6379:6379"
    healthcheck:
      test: ["CMD", "redis-cli", "-a", "worksphere123", "ping"]
      interval: 10s
      timeout: 5s
      retries: 10

  django:
    build:
      context: .
      dockerfile: Dockerfile
    environment:
      DJANGO_SETTINGS_MODULE: worksphere.settings
      DB_HOST: postgres
      DB_PORT: "5432"
      DB_NAME: worksphere_hr
      DB_USER: worksphere
      DB_PASSWORD: worksphere123
      REDIS_URL: "redis://:worksphere123@redis:6379/0"
    command: >
      sh -c "
        python manage.py wait_for_db &&
        python manage.py migrate --noinput &&
        gunicorn worksphere.wsgi:application --config gunicorn.conf.py
      "
    depends_on:
      postgres:
        condition: service_healthy
      redis:
        condition: service_healthy
    ports:
      - "8000:8000"
    healthcheck:
      test: ["CMD-SHELL", "curl -fsS http://localhost:8000/health/ >/dev/null || exit 1"]
      interval: 10s
      timeout: 5s
      retries: 12

  celery:
    build:
      context: .
      dockerfile: Dockerfile
    command: >
      sh -c "
        python manage.py wait_for_db &&
        celery -A worksphere worker -l info
      "
    depends_on:
      postgres:
        condition: service_healthy
      redis:
        condition: service_healthy

  nginx:
    image: nginx:1.25-alpine
    ports:
      - "80:80"
    volumes:
      - ./nginx/nginx.conf:/etc/nginx/nginx.conf:ro
    depends_on:
      django:
        condition: service_healthy

volumes:
  postgres_data:
```

### Why this compose file works

- each service is isolated
- health checks control startup timing
- `depends_on` ensures correct order
- environment variables match app settings
- ports expose services correctly
- volumes preserve database data

---

## 7. Best Practices for Docker and Compose

### For Dockerfile

- use a small base image
- install only needed OS packages
- keep layers cache-friendly
- use non-root users
- add health checks
- avoid hardcoded secrets in source control

### For Docker Compose

- keep app environment in `.env` when possible
- use health checks for db, redis, app, and workers
- do not rely on container start order alone
- mount persistent volumes for database and uploads
- ensure service dependencies are explicitly defined

---

## 8. Troubleshooting Checklist for This App

Use this quick checklist when production issues happen:

1. `docker compose ps`
2. `docker compose logs -f django`
3. `docker compose logs -f nginx`
4. `docker compose logs -f celery`
5. `curl http://localhost:8000/health/`
6. `docker compose exec postgres pg_isready ...`
7. `docker compose exec redis redis-cli -a worksphere123 ping`
8. `docker compose exec django python manage.py migrate`
9. `docker compose exec django python manage.py collectstatic --noinput`
10. `docker compose restart nginx django`

---

## 9. Real Issue Solved in This Project

One of the major problems in this project was:

- Nginx was trying to route traffic before Django was ready
- the app showed a startup page or 502/503 response
- root cause: missing or weak startup ordering

The fix used:

- Django healthcheck
- Redis/Postgres health checks
- `depends_on: condition: service_healthy` for Nginx

This is a standard DevOps pattern and should be remembered for interview questions.

---

## 10. Interview-Ready Explanation

If asked in an interview: "How do you troubleshoot a containerized Django app?"

You can say:

> I first check container health and logs, verify database and Redis connectivity, confirm environment variables, inspect migration status, ensure the app has a health endpoint, and then validate startup order using Docker health checks and dependency conditions. I also check Nginx upstream readiness to avoid proxying to containers that are still booting.

That shows strong DevOps understanding.

---

## 11. Final Advice

For DevOps engineering preparation, focus on these four high-value topics:

- Docker image building
- container health checks
- service dependency ordering
- log-driven troubleshooting

This application is a good real-world example of how container startup order and health checks directly affect system reliability.
