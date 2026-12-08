# like OpenSSL's Makefile, DESTDIR is set here: the environment can't override it, only the command line
DESTDIR=
PREFIX=/usr/local

all:
	@true

install:
	mkdir -p $(DESTDIR)$(PREFIX)/share/accmake
	install -m 644 data.txt $(DESTDIR)$(PREFIX)/share/accmake/data.txt
