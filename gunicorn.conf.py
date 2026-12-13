
import os
import logging

bind = f"0.0.0.0:{os.environ.get('PORT', '10000')}"
workers = 1
threads = 4
timeout = 120

logger = logging.getLogger("gunicorn.error")

def post_worker_init(worker):
    import scanner

    logger.info("Starting scanner after Gunicorn worker initialization...")
    scanner.start_background()
    logger.info("Scanner background thread started.")
