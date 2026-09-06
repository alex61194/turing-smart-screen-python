# SPDX-License-Identifier: GPL-3.0-or-later
#
# turing-smart-screen-python - a Python system monitor and library for USB-C displays like Turing Smart Screen or XuanFang
# https://github.com/mathoudebine/turing-smart-screen-python/
#
# Copyright (C) 2021 Matthieu Houdebine (mathoudebine)
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

import locale
import logging
import os
import sys
from logging.handlers import RotatingFileHandler

# use current locale for date/time formatting in logs
try:
    locale.setlocale(locale.LC_ALL, '')
except Exception:
    pass

class SafeRotatingFileHandler(RotatingFileHandler):
    def doRollover(self):
        try:
            super().doRollover()
        except (PermissionError, OSError):
            pass

_handlers = [
    SafeRotatingFileHandler("log.log", maxBytes=2000000, backupCount=3, encoding="utf-8", delay=True),
]
if sys.stdout is not None:
    _handlers.append(logging.StreamHandler(sys.stdout))
elif sys.stderr is not None:
    _handlers.append(logging.StreamHandler(sys.stderr))

logging.basicConfig(
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=_handlers,
    datefmt='%x %X'
)

logger = logging.getLogger('turing')
# DEBUG genera ~600 KB/dia de ruido en produccion. Subir a DEBUG solo para diagnostico.
logger.setLevel(logging.INFO)
