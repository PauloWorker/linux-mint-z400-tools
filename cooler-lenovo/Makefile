CC = gcc
CFLAGS = -O2 -Wall -Wextra -std=c11

all: lenovo-fan-guard

lenovo-fan-guard: lenovo-fan-guard.c
	$(CC) $(CFLAGS) -o $@ $<
	strip $@

clean:
	rm -f lenovo-fan-guard

.PHONY: all clean
