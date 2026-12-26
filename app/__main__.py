import os

from .http_api import dev_mode_enabled, serve

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    db_path = os.environ.get("BATCH_PASSPORT_DB", "data/batch_passport.db")
    if db_path != ":memory:":
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
    serve(port, db_path, dev_mode_enabled())
