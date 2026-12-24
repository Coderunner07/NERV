[ "$(python3 greet.py Ada)" = 'Hello, Ada!' ] && [ "$(python3 greet.py Bo --times 2 --shout)" = "$(printf 'HELLO, BO!\nHELLO, BO!')" ] && ! python3 greet.py 2>/dev/null
