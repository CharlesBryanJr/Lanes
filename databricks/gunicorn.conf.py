import os

bind = "0.0.0.0:" + os.environ.get("DATABRICKS_APP_PORT", "8000")
