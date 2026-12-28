"""Give every visitor a separate folder, with a separate database and separate uploads.

app.py calls `enter` at the start of every screen update. After that, database.py and
pipeline.py ask `folder()` where to read and write. There is no shared folder to fall back
to: without `enter`, `folder()` fails. So one visitor can never see the data of another.
"""

import logging
import os
import re
import shutil
import time
import uuid
from contextvars import ContextVar

from core import config

logger = logging.getLogger("invoiceiq.visitors")

# Streamlit handles each visitor in a separate thread, and each thread has its own value here.
_folder = ContextVar("visitor_folder")


def new_id():
    """A long random name that nobody can guess. It is never shown or put in a link."""
    return uuid.uuid4().hex


def enter(visitor_id):
    """Use the folder of this visitor from now on. It is created if it does not exist."""
    if not re.fullmatch(r"[0-9a-f]{32}", visitor_id):
        raise ValueError("This is not a visitor id.")
    folder = config.STORAGE_FOLDER / "visitors" / visitor_id
    folder.mkdir(parents=True, exist_ok=True)
    os.utime(folder)  # shows delete_old that this visitor is still active
    _folder.set(folder)


def folder():
    return _folder.get()


def delete_old():
    """Delete the folders of visitors who were not active for some time."""
    limit = time.time() - config.KEEP_VISITOR_HOURS * 3600
    for path in (config.STORAGE_FOLDER / "visitors").glob("*"):
        try:
            if path.stat().st_mtime < limit:
                shutil.rmtree(path)
                logger.info("Old visitor data was deleted")
        except OSError:  # another visitor deleted it at the same moment, or a file is in use
            logger.warning("Old visitor data could not be deleted")
