## 🚀 Local Setup

1. **Clone the repository and create a virtual environment:**
   ```bash
   git clone https://github.com/someone-is-here/FreightArt_Backend.git
   cd FrightArt
   python -m venv .venv
   source .venv/bin/activate   # On Windows: .venv\Scripts\activate
   ```

2. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Create a `.env` file in the project root:**
   ```env
   SECRET_KEY=your-django-secret-key
   DEBUG=True

   # Database Configuration (use 'sqlite' for local dev or 'postgres' for PostgreSQL)
   DB_DRIVER=postgres
   PG_DB=freight_art
   PG_USER=postgres
   PG_PASSWORD=your-db-password
   PG_HOST=localhost
   PG_PORT=5432
   ```

4. **Apply database migrations and run the server:**
   ```bash
   python manage.py migrate
   python manage.py runserver
   ```

The API will be available locally at `http://127.0.0`.

---

## ☁️ Production Deployment (Render)

- **Build Command:**
  ```bash
  pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate
  ```
- **Start Command:**
  ```bash
  gunicorn freight_art.wsgi:application
  ```
- **Required Environment Variables:**

  | Variable | Description | Example |
  | :--- | :--- | :--- |
  | `SECRET_KEY` | Django cryptographic secret key | `django-insecure-...` |
  | `DEBUG` | Enable/disable debug mode (`False` in production) | `False` |
  | `DB_DRIVER` | Database engine selector | `postgres` |
  | `PG_DB` | PostgreSQL database name | `freight_art` |
  | `PG_USER` | PostgreSQL database username | `freight_art_user` |
  | `PG_PASSWORD` | PostgreSQL database password | `••••••••••••` |
  | `PG_HOST` | PostgreSQL host address | `://render.com` |
  | `PG_PORT` | PostgreSQL port | `5432` |
