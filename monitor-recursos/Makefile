CC = gcc
CFLAGS = -O2 -Wall -Wextra -Wno-format-truncation -std=c11 $(shell pkg-config --cflags ncursesw)
LDFLAGS = $(shell pkg-config --libs ncursesw) -lm

all: monitor-recursos

monitor-recursos: monitor_recursos.c
	$(CC) $(CFLAGS) -o $@ $< $(LDFLAGS)
	strip $@

clean:
	rm -f monitor-recursos

.PHONY: all clean
