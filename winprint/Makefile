CC = gcc
CFLAGS = -O2 -Wall -Wextra -std=c11 $(shell pkg-config --cflags gtk+-3.0)
LDFLAGS = $(shell pkg-config --libs gtk+-3.0) -lm

all: winprint

winprint: winprint.c
	$(CC) $(CFLAGS) -o $@ $< $(LDFLAGS)
	strip $@

clean:
	rm -f winprint

.PHONY: all clean
