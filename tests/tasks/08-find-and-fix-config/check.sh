python3 -c 'from app.net.client import timeout; from app import defaults as d, ui; assert (timeout(), d.RETRIES, d.PAGE_SIZE, ui.SPINNER_SECONDS)==(30,3,30,3)'
