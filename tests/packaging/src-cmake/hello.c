#include <zlib.h>
#include "hello.h"

const char *hello_zlib_version(void)
{
	return zlibVersion();
}
