"""Список модулей для сборки в exe (PyInstaller).

Код TG WS Proxy лежит в data/tg-ws-proxy и подгружается с диска, поэтому сборщик
не видит его импорты. Здесь они перечислены явно — с запасом, чтобы новые версии
прокси работали после обновления без пересборки FLEETHUB. Сам файл не выполняется.
"""
# ruff: noqa: F401
import argparse
import asyncio
import base64
import binascii
import bisect
import collections
import concurrent.futures
import contextlib
import copy
import ctypes
import ctypes.util
import dataclasses
import datetime
import enum
import errno
import functools
import hashlib
import heapq
import hmac
import http.client
import io
import ipaddress
import itertools
import json
import logging
import logging.handlers
import math
import os
import pathlib
import platform
import queue
import random
import re
import secrets
import selectors
import shutil
import signal
import socket
import ssl
import statistics
import string
import struct
import tempfile
import textwrap
import threading
import time
import traceback
import typing
import urllib.error
import urllib.parse
import urllib.request
import uuid
import weakref
import zlib

import certifi
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

# TG WS Proxy 1.11+: мультиплексирование медиа через HTTP/2
import h2.config
import h2.connection
import h2.errors
import h2.events
import h2.exceptions
import h2.settings
import httpx
