# -*- coding: utf-8 -*-
"""Windows screen annotation overlay. Requires Python 3.10+ and PySide6.

Ctrl+Shift: hold to draw; left drag = pen, right drag = eraser.
Ctrl+Shift+Alt: clear all; Ctrl+Shift+X/C: red/blue; Ctrl+Shift+Z: settings.
Settings remain open while drawing; changes apply immediately. Exit using the tray menu.
Run as .pyw to stay in the notification area without a console.
The overlay excludes the taskbar and never covers the entire monitor.
The overlay does not record or capture the screen. Network access is limited to
opt-in GitHub update checks; no screen, key, or usage data is transmitted.
"""
import sys
import ctypes
import base64
import os
import shutil
import subprocess
import ast
import hashlib
import json
import re
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from collections import deque
from ctypes import wintypes

if sys.platform != 'win32':
    raise SystemExit('This program requires Windows.')

try:
    from PySide6.QtCore import Qt, QPointF, QRect, QRectF, QSettings, QObject, Signal, Slot, QTimer
    from PySide6.QtGui import QColor, QCursor, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import (
        QApplication, QWidget, QSystemTrayIcon, QMenu, QDialog, QLabel,
        QVBoxLayout, QHBoxLayout, QGridLayout, QPushButton, QSlider,
        QColorDialog, QMessageBox, QInputDialog,
    )
except ImportError:
    ctypes.windll.user32.MessageBoxW(None,
        'PySide6가 필요합니다. 명령 프롬프트에서 py -m pip install PySide6 를 실행하세요.',
        'Sketchit', 0x10)
    raise SystemExit(1)

user32 = ctypes.WinDLL('user32', use_last_error=True)
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
get_style = getattr(user32, 'GetWindowLongPtrW', None) or user32.GetWindowLongW
set_style = getattr(user32, 'SetWindowLongPtrW', None) or user32.SetWindowLongW
get_style.argtypes = [wintypes.HWND, ctypes.c_int]
get_style.restype = ctypes.c_ssize_t
set_style.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
set_style.restype = ctypes.c_ssize_t
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.SetWindowPos.restype = wintypes.BOOL

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x20
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x80
SWP_FLAGS = 0x0001 | 0x0002 | 0x0010 | 0x0020  # no size, move, activate; frame changed
HWND_TOPMOST = wintypes.HWND(-1)
VK_CONTROL, VK_SHIFT, VK_MENU = 0x11, 0x10, 0x12
CTRL_KEYS = frozenset((VK_CONTROL, 0xA2, 0xA3))
SHIFT_KEYS = frozenset((VK_SHIFT, 0xA0, 0xA1))
ALT_KEYS = frozenset((VK_MENU, 0xA4, 0xA5))
ACTION_KEYS = {ord('X'): 'red', ord('C'): 'blue'}
WH_KEYBOARD_LL, WH_MOUSE_LL = 13, 14
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x100, 0x101, 0x104, 0x105
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP = 0x200, 0x201, 0x202
WM_RBUTTONDOWN, WM_RBUTTONUP = 0x204, 0x205
LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [('vkCode', wintypes.DWORD), ('scanCode', wintypes.DWORD),
                ('flags', wintypes.DWORD), ('time', wintypes.DWORD),
                ('dwExtraInfo', ctypes.c_size_t)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [('pt', wintypes.POINT), ('mouseData', wintypes.DWORD),
                ('flags', wintypes.DWORD), ('time', wintypes.DWORD),
                ('dwExtraInfo', ctypes.c_size_t)]


user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.SetWindowsHookExW.restype = wintypes.HANDLE
user32.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.OpenMutexW.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
APP_VERSION = '1.8'
SKETCHIT_UPDATE_PROTOCOL = 1
# Official public distribution repository. The user opts in before any network access.
DEFAULT_UPDATE_REPO = 'hwanbinkim/Sketchit'
RED, BLUE = '#ef2323', '#1677ff'
PEN_WIDTH, ERASER_WIDTH = 3, 28  # logical pixels
COLOR_PALETTE = (
    ('빨강', RED), ('파랑', BLUE), ('노랑', '#f6d32d'), ('초록', '#21a653'),
    ('주황', '#ff8724'), ('보라', '#9b59e4'), ('검정', '#14171c'), ('흰색', '#ffffff'),
)
APP_DIR = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'Sketchit'
INSTALLED_SCRIPT = APP_DIR / 'sketchit.pyw'

# Bundled multi-resolution Windows icon; a distinct filename avoids old icon-cache entries.
ICON_FILE_NAME = 'Sketchit-pencil-v1.ico'
ICON_ICO_B64 = (
    'AAABAAgAEBAAAAAAIAA1AgAAhgAAABgYAAAAACAAiAMAALsCAAAgIAAAAAAgAA0FAABDBgAAKCgAAAAAIAAXBwAAUAsAADAwAAAA'
    'ACAAUAkAAGcSAABAQAAAAAAgAPwNAAC3GwAAgIAAAAAAIAB0IwAAsykAAAAAAAAAACAAJFEAACdNAACJUE5HDQoaCgAAAA1JSERS'
    'AAAAEAAAABAIBgAAAB/z/2EAAAH8SURBVHiclZI/aFNRFMbPeblNYpOU2KEWC0alg0pKihZScAk2k4iDJqLgoqCzOHQqvLsISqGD'
    'uJhBcLCFh5SY8GyjlPgPUQQRxCJtrK0BobQ0SG1MXl/e5+CLJk3A5FvucM/vu+d85xK1IACKpmmOVmobpKqqUmvUFqwBDhsMAjhK'
    'RJTNZkVLMP7BhyduJzYm7iRKAKI7u2rqBsDBzBUAgZnM3OzqRmH3u/cfAQt6oVA47/f7k1JKhZmtBgMAig33TCf12YP9/fvOxQKV'
    'smlR+ulzp9fbOX310sVeZl5VVVURTWALQFcyPaMHDuw/pHS4zNxSXvj83ebQYJCGjw2OEdF6tbY2YbZhV0rPPNrb1zfk9nSZC0sr'
    'Yn4ht20UN8XlC2fGQ6GBG1JKMLNFRKRUYSklA9iV0jNaz57eiM/fbX7OLYvc1/z2ZmG94+zJE3cHgkdGVVUVUkrUzV1dTalUii1+'
    'WcbbD/NGau4NxhOTxrWxm3j56vWU2+WieDzuAMC1LNsdCGY2f5XLt9xO5/UHD9Pmp8UVpVjccp6KhB9HRyKnmRn4M2fd69UQLSKi'
    'b/nvIeHqFOHhsPB4vESV8ovoSCRmZ8M74b/h2af33v3JNf3Js/yPn1tTAK4A8Fa30+y/1BmsAT7DMI4D8DS7b0uaBkcWEO3CDKAh'
    '5f/pN0QTGeYIUif+AAAAAElFTkSuQmCCiVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAYAAADgdz34AAADT0lEQVR4nM2VWUyTWRTH'
    'z+n3lY6tmHHwReLyMHES0bhMcKKoUYyiJI4ahSZKcI2OcRISjYm8GBafZh5M9MWYuCUuQzDFGFwiUYoYGJSyFSxaNqUWFcStfC3t'
    'd7/vPw/zNRKUxYXE83Luw72//7nnnnMP0fdqABgAjxl8wNo0JnAAZgA/jCQifybcxMw6gJ88j7wlQggbgLXM3AZAZmbxNZGbiIgB'
    '2No7Oit2/XkQmzJ2o7bO7QMwx9jzUcCjyh8AZmYCIPt8/qILBZeTXvS8FiaLVcv/+9iUisr7pQAWMbMYnK4RBQCw3W43WSwxelfX'
    'y0tFxTdTtmy2i20Z6XIoqEgx1ljtr+Mn40pul90CkPL/kQ8iwwoA4NzcXMnhcGhdz7tPXym+kZacvEy12mLl8T9OoqVLkoihSxGd'
    'w9du3YlVlGAmM2Mgd0gBZqaysjIpLy9P9PUpRwsdV3cu+G2BGj853lxZ3UCBgEKT46dQzDirNsEiW/7YkfnYZrNmG1WmRTlDVlF1'
    'dbU5MTFRBZBz6tzF/QkJM9UZM342362sIRBRMBik2saHGomIlH1g37NZCb+kMrM/WmnD3sDpdMoGfP+58wW5U6dNF/PmzTXfq6oj'
    'VWgUDIbI/cird/s7pT2Z6b2/zp+byswdAKSB8E/ewIhAANh5scBxdGJcnFictFAq/7eG+sMqRdQINXlb9c62Ft67NV1ZsnjhWmZu'
    'GqoPTIPgktFIy4uvl5zWibXVq1ZJFQ9qORAMkRAqeR63obXZQ9vtv4uVK5ZtYOaq4ZqMBwnIzCxCofCxPkXJet7do756FzL3vnlP'
    'qhqh5pZ2NLob9Iz1KVLaxnWbmLlopA4e/AY6EVEo3D9rUtxExFgsptLSUgr0BajD54e7oUFPS02W0jau28HMRS6Xyzzq7yH6ifn9'
    'fmuoP9z1+r2C+uY2rbyqVsvKzlfX2HdFzp4vAIAsIiKXy2UeFXiAgMnws72tHWq9p0WtrGnSm9ufocn7BNdu3oYQ4vAXwQ2wbPjM'
    'Q4eP4MSZC+h5G4D/Rc+T/oj6D4AMIqLCwkKJ+QvmDACJiKj3zbt8d6On/OlTXzaAJADW6J6cnJyvHy4Axn9KPBrAtzJ2Op2yAf62'
    'c3fMBvlY2X9rD/3aSbYf/wAAAABJRU5ErkJggolQTkcNChoKAAAADUlIRFIAAAAgAAAAIAgGAAAAc3p69AAABNRJREFUeJztVmls'
    'VFUUPuctzAwjiCUgLSApLRTDvoSCaFiKgSBotIpKDBgNkdSIQrGhaqQSEBAIpGwaSAiJSxwMkQQEtdiirchaOpROl1k7LQW6zHQ6'
    '02ln3pvPH7wmRaYwRZY/fL/ue/e+833nvO/ec4ke4SGD71UgAExEgvYYYWbcq9ixkt/x3X0jB8Amk0kEkAtgf11dnVGbEx8EuaiN'
    'v/vh4M/I3b0XAAoBxN1XERq5pI33HDp8FKkz57enznoxtH7TNgAoBjBQm5e6iiN0NREDRGZWAGz4/cTJZZu27VKeSkzqMXrMWPlI'
    '3p9K9ufrxilKpABAsrYuaiXuSgAASQua/Vteweq8/L+UA/t2Sb0MEjU0NNDIkaOkorNmdUXWp8nBYFsBgHHMrAK4ha/bAgDIGnlG'
    '4d9nvjxy7FdlVeaHYkJ8PL2+8DWSRKbGxkYanpIillnd6geZ2QPdNXV5ABJvfH6ziG4J0DIPA3jr3PmSXd//+JOavTpLFATm4tIK'
    '8vrb6NX0dDL21JHH00QJgwYK5lKLGggE+hJRz2hnQ8wCOpV9gbnUcmDv/gORrI9XCnq9jqvs1VR7tZ4EJhJEiRKTUygCoNJySf06'
    'd7M4IiV5OTNfNplMIjNHOsft0p1dkM+w2pwHd+7Zy5mZHyHuiT5cYXORw32VZFkmAHSpzEKBYBu1eD3KV2s/kyeMG72GmXcAEJhZ'
    '7XYFOpFPqqmtO7xl+w7d+xnLkBA/QLA63WRzXSFZvpFHWUUVtbaF6OLZf5SVGe/K0597Ziszr9ViRKLFv60AAB1bbURDo+foxs3b'
    'e7+9ZHFkWPJQwe50U5WjhkRRIIGZyiut5G9to5Jzp8PvLXlDmjd39j5mXqWdAbdkfkcBHSUDMMTX4j++fuPW/unpL6tjx4wW7C43'
    'VdhriJlJkkSqsNrJFwiS+cJZ5c1X5skL0186yMxLtb2v3q4xRfWA1kgAIKG+wXNsx+5vhqTNnqVOnZoqOpxuKre5CQDpeshUaXOQ'
    't8VPl0uKlRfSnpXeWbzoOBEt0rbbHbtiVxUQtQ+zqmz2p/UGQ3junFmiq7qGLDYXKapKOl0PsjmrqdHbTJbLl5RpE0dKyzOWFhFR'
    'eofZYmnJUSuQk5MTISLy+QPjp6ROjPTr11covlhK9c1BCoXCpNfryVVdQ9cbm8haUa6MShosfZK14iIRLWDmVu33RTXdfxG1jzMz'
    'APTytQSqwPykwaDHocO/8JnzZnp+zhyyO5xUXXuVnA67OuBxvbhlwxdWWZamM/MVzbhdmi4WAQIzR/z+9vEq1PNqRCVPs4/9wRCd'
    'KiqiYrOF+sYPJpfToRqoXdy+eUOt0aifzsy27pITRfeAQESkUnhM78cMHAqHVa/PT6G2dpoxcyZNnjQ2crrwZFgIB8RN69Y0GY36'
    'eXdLTnSbk1AUxAll5VUk6gxQ1YgKAE0ej5iWliYMTx4qDBrQvzUurs98ZjZ3HFbdJY+Kjrtc7ZVrf0yZMVdZsToH7mse1Hv8aPD4'
    '4G1usQH4FsA0bf3/uvHc5IFOBuxTZqm8XnjqtDwsKbFp8qQJF4z6nidIpAIiKmHmoLY+ZrfHhI7svd5gUnt7OBfAAgD9o6wTo10u'
    '7hsACAAkkwniA7tu5+fnS1qmD4bwER4W/gX+ZM7ErXuQpAAAAABJRU5ErkJggolQTkcNChoKAAAADUlIRFIAAAAoAAAAKAgGAAAA'
    'jP64bQAABt5JREFUeJztmHtQVNcdx7/n3nNBUCBAAfEBEemLBCwWO8Vap2rSWE2aTC2MbUk61cREI5Ook6Z2xgFta51Ek6DWmonR'
    'GJOYoCaVPkiZGJJOqpVsFRBYYHkTFnZ5LPve+/z1j+5mmA4IEQyZjt9/zr33nHvOZ36/3/mdB3BLt/R/LiISKysr+XRzjCoiYiOf'
    'R75Pu4hICJZriOgnoe9FRUXC9FEFRUQ8WO52DLvJ1j9IRPQyABa05PRBjoDb7vH66Pv3rlO/uXSl0mxpJSI6u2nTJilY//lDmkym'
    '0OAPy7JKD+QVqHc9UGCs+/lWys5dqVy5WktE9Pdjx/4UFWwnjtfnlAWtyURSTg5TiShPVfXSB3/xiN5hHRAyMrOYqijw+/2wmOu0'
    'Qwf28uXLci+Zzeb7MjIyBolIZIzpNxWQiDhjTFNVWs05yh7csFn87vJlTFF19s5f3sWcufMBIiiKgobaK9q+Pbv42h/cXdvT03Pv'
    'vHnzuolIYIwZo/U96fwUglMUZSnnOLe5cAfPysqkhwp+xgIBP9weNy58eAnJyXMQFhaGzOwl/Oldv9HcbnfW+vwfVQ4MDPwQgHks'
    'yEkFatA92tCQZ5EkSX9+amdRZELSbNr6+GZhaHAQ9oEhLM75NrIXZcJu6wURIDCGxd9aynfve1596+z5hfHx8S8wxujMmTOjevOG'
    'LRiKHZvNlh4bO7N8z95n4wxA/9Uvd4gOhwMBRUVdUztkWcb3VqxEREQELld9jMSk2SAiSBJHfHwsAPQBQF5e3qjj3BBgael/4To7'
    'O+ckJiaWv3D4xWRrn13f/8zvRafTCUVVca2xDaqqgnMOWQ5g9twUxCd0wuNxo7WpUd/19DbprhXLa3p7e3cUFZEAYGpiMBgr+sWL'
    'F+NSUlLKT7x6Ov1qda1+sOSA6PG4oWoa6pra4Q/IEEUBnHN0f2KFpa0daelfxd/On9ULH9sg5q27v6Wrq2tNampqf7BPmjRgMLlS'
    'WVlZZG5ubtm583/NKq94TztyuIQHAjI0TUd9UzvcXh+4KIJzDmufDS3tHYiOjkFlRble8OP7xUc2PNRjt9tXp6amWsdLMxMGDC30'
    'OTmPcpPpxbffe/8f33n1tdPa0SOHuGEY0DQNDZZODLs9n8LZ+wfQ1NKKqOho/POD941Vy5aI2598fMjh8KxJSkpqrays5Iwx7Xrj'
    'TggwCCcwxnQievOy6eo9zx38g3rkcIkkSRIURUZjaxcGHU5wLoJzEYNDDpibLIiKikbVxY+M7IyFbE/Rr71+v/++uLio2lB6Gm/s'
    'cRP1/8Ada2i0bNz21E6t5Pn9PDEhAQE5AEt7D6y2AXAuQhRFOF1u1NY1IHLmLFT/u4qSY2fSsaMHDU3T1kqSVDFRuIkCCowxg4ie'
    '6+zu2fbwY4XaM/v28gW3p8Lv96O1y4puq/1TOI/Xi5prDQifEQFzXS1FCKpx8uWjosDEfM7Zmc8CB4zj4lAAE9ETffaBbY9ueUL9'
    '7Z5iKS3tdvi8PnRabSPgBPj9AVyrb4QUHo5WSxNRwKWfeP0El7i4kbHPDjcuIIK5SVG0AjkQMFatWiFER0dDUzV099rR3tULzkUI'
    'ggBZUVFbb4YgcnzS1YlhW7f+9puneHiYtIMxdvxG4IDruJiIGGOMiChm2OmxRM6MTPD6fdTe1sEUncHaPwxVUcAlDk3TUVNXD1U3'
    'MNhvR2tDjfbOW6d4XGxMMWNs943CAddfixkA+HzqV8LDwxKcLheRQSw9fSFef+M0LM1NiLktBpqmoc7cCEXV4XIOo6nGpL5x8iUe'
    'FxtTMlk44PouFgAYRHpW5IwZ8AUCOgDe09eP9evz8corJ6FpGqSIWfD4/FAVGdX/+kh97fgfpbnJSccZY08Gd9djJuGJaAK7GVqs'
    'GwYEQYDL44XL40VUVBS2bNmMzrZmmKougwG49MEF7eih/dKX09POMcY2BnfL+lhL2FQA6gBAoG+IggBZVtigwwUuilAUBQBQWLgV'
    'cxLjjHfPn1NKnv0dz16UWZGfn/9TIhKKi4tpsnDAGJNkxAS5rdfW32K6Uh1/R2YWOZwuZug6EcEgMig8PFycFRnBmKFh4YKUSxUV'
    'NXevXp3tNQxjzB3ylKi0tFQMgi6pNzcb89MztS3bd6qXq836teZ2svY7yCdr5Pb4SJaVFiI63tjY+KXgP1N6Wht1kuTl5YUse6el'
    'tY1l3nmH+LX0NMxPTkBM9KwhLrCPRVG8IIZFfNjRgdoFC1ggCMduquVCCp1t/f7Aqf6BQd3pclcR0QEiWktEiaO0Fz/Xa43QPYrb'
    '7V9FRF8fpV4gIh4sbyrYhDsPWpUAGFMxO6dEpaUkTus9yi3d0hdA/wF/qu1OiyGkWgAAAABJRU5ErkJggolQTkcNChoKAAAADUlI'
    'RFIAAAAwAAAAMAgGAAAAVwL5hwAACRdJREFUeJztmHtwVOUZxp/vnO/sLdnshhALBjQSJoA1dIZbcCqG7bQzlk5EQGNDsIrYMIUp'
    'OihFO0XE4KWtVoqFMlGBCtaCWrwgeA9oLBYihkBIyGVDEnLdze5mb2d3z+XtH+w6tDUkIWHEmTx/ntv3e973+973nQOMaEQjGtFg'
    'RURsPZHwbXNckugCcPqumUgAl5eXW1taWjIS14iIfbtkAxARcQDweHp/QUQdRBQMh8MPxe+JV7SJiooKCQBcHs98ItJe3LGLNjzx'
    'ByIikuXoRuAKNpGIfEeH60dEFHlp52590tTZ6vXT5+irVq9ViIjkaPTP8WeFK+pclJWVcQBo6eiYRUT+N/a9Tdk5udqd9z1AS3/9'
    'W8qZ5aB7i1cqRESKou0EIBARG4yJy+aWiESHw6E2NbVPGT9mzP73PvzEunrtOn3qtJmC0WCEHA5j+qzZqKyu53cuuVcl0N2qqr2x'
    'efNmA2NMH6iJy2KAiETGmFbT1JSZmTn24OHPjqRvKHlae6JkvSCHAwiFwuASRyQSwdRpM3D2XBdfWFCkyJHIbatWrXqnvLzcOlAT'
    'w35oiEhgjOlVVVXfy8nJOVxZdWrS0vtWaM8+83sxb86NKPv0czz3l22wWEfBZDRCURRYLBacqamGmUN9ddd2nj561L8bGztvnThx'
    'bDcRMcYY9bXesGYgAf/FF1+k5OTk7G9sOjtp6S9XqhtLHhNzc2eita0TubNm4q6iInjdXYhEIpAkCeFwGJOmfB8qJL6gYIna3NKW'
    'e801oz9yu92JXtFnoIfNQDzd9Ozevebc3Ny3OrvdM35etExd+5sHucORB7fbA4vZjIrKahjMVhQWFiLo9yIUCkGSDAiFQsjKngxu'
    'SuZFdy9TJInn2Gy2GfHo98k5LAYSESooKBAeuOOOPf5AaO6igiKluHgZn39rPlwuN8xmI+rPnkOnywtVjSEt/SoULl4MJRpGMOCH'
    '0WhENBqB29VFC2+7VdR0XYtEIs7EEn2tzYcJXmCMaYqi7dJULf+22wvVRYsWSnctWYyu7m6YzWY0tbSjua0LBolD13WoigJRMiD7'
    '+hycOH4MRqMB1VWVtDD/Fm31/St4KBRZZrVaTyYKQl/rDykDcXiRMaZFItGtnAtL5t9eqObl5fEVvypGd3c3zCYjWtu64Gxp/xqe'
    'iyIi0Si+OnEKBIZps25EVeWX+InjJu3xRx/hfn/wweRk8/b+4IEhViEi4owxNSTLT1lMpofvWHyPcm1mplSyYT1cLjdMJgPau3pQ'
    '29AMURRARBBFEbFYDCeqayDLESQnJ+PTTz7ElAnj1dKtm3g4HNmQlGR+LPHt/hguOQMVFRUSY0wNBsNrLSbTw0uLV6qj0kZLG9av'
    'g9vdA5PRgG63F2caz8MDgCAIUFUVp2rqEArLsKak4Mhnh5CRlqKUbt3EYzH1uQQ8gItGPqFLykAiOj6ff4XNZt2yavXDqsfrE7du'
    '2cz8/gAkSYTHF8DJ2kYwdn4JxhiICCdP18Lr64XNbkfFkXJIFFPfev0fXNPUHQaDdC8RiQD0i9X+CzXoQ5yA9/h8i20265bfrX9C'
    'a21rF7e/sI0Fg0FwLsAfCKG6zvl/754+Uw+Ptxd2ux1Vxyughv3qvn17OEF/PQ4vDAZ+0AYS8C6XJz/VZnv5j396Xj92vFJ4eeeL'
    'LBqLgTEgLEdwstYJTSMIwvnoC4KAmroGuNw9sNvtqK0+iZ7OVvWdN17lZpPxg9LS0sWJPjIY+EEZiHdZ1esNzLXbk/due2GnsP/g'
    'B7T75e2MMQZN0xBTVFTVOKGoKkRRPF9xOEddgxOdXd2w2exw1tehuf60+s+9u/moVPuRQ4cOLSouLlYBXHRkGJKBRHR8Pt9MqzX5'
    'zT2v7zPt+vsefef2UsFsNiMajULXdVTVNCISi4HH4SWJo8HZjHPtHUhJScG51macrjym7dm9nY/PGFt19OjRfIfDEUyMIIOFH7AB'
    'xFOrqvR8W0eHbeNTz6gvlv6Vjx07Bl6vD4IgoKrWibAsg3Meh5dwtqUVza1tSLZa4erqxPF/HdZ2lG4RJ2VPdNbVtc7Lzc3t2bu3'
    '/1p/MfVbhRLTIBGN8gdCDUxg9uOVVWhpOcduvnkOjEYjvjpVh95A8L/gW9vaUd/YBEtSEgK9Phx6/11ty6Y/iI68mzqczra5WVnj'
    '6gbSqPrTQDIgANDCYSXbYDCkhmSZZs2cwbImXAe3qweeYBSBkAxREL6G7+jsQn3jWZjNZsihEA69/67+1OPrREfeTd6zbW3zsrLG'
    '1ZWVlQ2oUQ0Erj8xABAE7QcmowQGaP5AAOnp6QjJMjZt2gQiHVwygIsiut1unGlwwmQyQlUUfHzgbf2Rh+5n8/N/Kre3t8+/bty4'
    'SiLiDodjyPADNQAAUHWaDpwfCw2SBI/XC3taOvJ/dgt27XgJcjiEQDiM07V14FwCAHz47pu0cvlS3FV0p9bh8tyekZHx2UBHhIFq'
    'IFvo/B4lTFU0HYhnxOMLIBiSMdfhgMViwSt/24HrpuQgyWoD6Rref2cfFRUs0FcsXyZ6ensLr74q7cBww38N05cuOMBpgUCoXgNS'
    'iYh8/iBzeXzgggBF1WC323C6uhpbtm7DhMlTUfnlUfrxnNnakyXreG9vYLndnlJKRBJjTBlOeKCfLfTaa68JACDLcrbRZEw1GQ0U'
    'icaYx+eHKAggAJLE0dvbi8lTpmDNmodw4tjn+uxpOeqTJeu4PxRaE4fnlwMe6D8DnDGmEtHyto7ubfsPvKfeMm8ed/d4Eveh6zoB'
    '0AFQWqpdJF1lEzPHQ1X1EkkSH70c2+ZCDbSRTW9odGLDxqfR1NpGCxcsIDDoXBSEVJtdGD0qVUxJNiEclpFkMTdEYrFXzEbjY/HJ'
    'ckh1vj/1V4USi+cceO8jVeSS/mVFBfN7e4QZUyfzG7KzhIyr0twWo3hQVZQ1BonPPHjw4A1xeMYY0y5lvhmM+txCF3bgXn+w9fMj'
    'Ry1XXz0GEzKvjZmMxioAhwUBH8syP5aSwtz/8+6QO+yQFU8/wuHYD+VItJmIdhHRPUQ08RueFYiIX5H/+okohYiSvuE6v2J/iX+T'
    'iEgsi0f522YZlOK/u78bUR7RiEb03dN/AOZvBlDAbgYCAAAAAElFTkSuQmCCiVBORw0KGgoAAAANSUhEUgAAAEAAAABACAYAAACq'
    'aXHeAAANw0lEQVR4nO1ae3xU5Zl+vsuZmWSuQS11AQEhWtwFkSrayrJktVq2aK2yCCIoFKlRW/XXX62ACuUiWi2iKOUm9UaxbkV/'
    '4tKutygqCARFgiSTGxASk5Bk5sw5cz+Xd/+YGRpadktupLV5/pzf+c68z/O93/c97/sdoA996EMf+tCHPvyjgvV2AP8XiIgB4MjE'
    'aDPG7F4O6fQhS/7Pf+M98V+yJ17aFRARZ4zZmqadJYRjHGANtIR4mzFWQUSSMWb2dow9htwsR6PRs+Px1EHKIp02v1TV2NjsM39z'
    'k9YtyJEnooAei+8lItr4/Kb00kceTxMRGYYZDofDV2Sf+WqJQESciBgR5WlatISIaN2zLxiDz7uQBg0fST++9z4znTYonTYSkUjk'
    '2uyYr4YIWeKciKSm6VuJiDa/ssUYct4o+t5/3kpTf3gPDf3GaLp1zh1WNBYnwzRNVdenZ8d2WYQe2VlPFbmjjjFmq5r2otfrmbTt'
    'j+8YDzy0WBaO+Bf0O7M/hJS49PJ/w0c7d/NZt91haxGd+z2el1RVv5MxZpaUlMiTnRqnil7zAUTE3n//fVFUVGSGI/qvAz7P7R98'
    'uMOYddsdyrDzRmDAOUOQSqUAAEIIkG1j7+4dGD50MK1b/ST909n9eSSiLwgEfA8TkUDGK1BH4+gVAbIzJhhjZiSiL/f5PPeXfrrP'
    'nH7LbXL8+H9Fw7E2+PxnQEoBy7IAAFwIMAD79nyC/mf1o/W/fso+d+hgoWnR5X6/d352E6WOitBbS0AwxkxV1eb7fJ77K4LV5s23'
    'zBVXX/UdrFr5GK6deCVqqipgWTaEEAAAsiwQES4a+y20qTqbMWsuP1heafp8nnm6Hn0m5xQ7uhxOuwClpaVKhrx+p9/vXXakrt6c'
    'OmOW+Pbll7Elix9CW0jFzdOm4u47b0Pd4UqYpgkhJAgAEcGybYwacwnSFtiM2XPlnr37TI/HfYemRTchs59QR0Q4rUugtLRUufji'
    'i41QJHJzwOd7sflYi3Xd5Ol80KCBbM3qVUin08dT3u/3Y+OLm/HbzS9jyNBCOJxOmKYJxjIhK4qCyvIyRNUwnlr5mFk0/nIZiyW2'
    'ut15MwFoOMXlcNoEyNnYUEj7vseT92osFmc3TJ3JHE4ne27jOgCAYRjgnINzjrKKasRTJqorg9jy6u/x9QGD4Xa7YRjGCSIcrq5E'
    'W0sTHlm2yJg08SolFovN8ng8z5WUkCwq+uu2+bQsgRz5lnD4Crfb9bJhGHzmD2+HaZls/ZqnwRg7Tl4IjmBNHVpDGpKJBM7/xghM'
    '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'
    '3OX3R1VBC8060mz1eR7+AKreuvWec8977vmeewsoU6ZMmTJlypQpU6ZMmTJlypQpU6ZMmTJlypQpU6ZMmTJlypQpU6ZMmTLdUEqR'
    'Qz2GA+WIHfihRClFUbh3EoAihCilFCGEqEM8tDIHm55m+4YNG3x7+v/DmSNqsIcapZRGCJEO55cLT5ylUa2PBtUXIIMI1f6sUzqp'
    '++sO9XjLfIosWrSIAYBt25NVESGVchxPZXP5wt+FeGXZsmU6UHCCQzviMp8aSikGAPm8cyPnQiVTGS8WT7rZnM05VyKRTMtYPOkp'
    'pRTn/HdKKX/xfWUnONIpGT9re5e6nsdT6ayIxZPSdbla29Kq/uut/1GxeFLl8raKxhIFJ3D535RSNcX300P7DcocMNtnvud9w+Mi'
    'l87kRFckLpVS6qWf/FyN+uzZ6sSho9UNt0xUqXRGZXO2ikQLTmDbztJsNnt88TplJzjS2D7zs+6ZXIh4NptXXdG4UEqpX/7qDTV4'
    '+Glq1OlnqdO+8C/qpGFj1OXX3KAikajK267qisY9qZRyPV6Xz6sh3a93uFFeBfSAUooSQoTjqFM1Kv/KOe+XyWRlbU1Y++Of/4Ip'
    'd90PyzRgWD4YhoFcNo10JotTR52C556aiz61fZBMp3k4XMUg5TrOvYssy6pXSjFCCD/U36875SRlJ0rGz+fzQzVN/EFK1S+dzsja'
    'mrD29uJ3cfd902GaBjRKceLgoRh6yhhUhMKoCARQV9+Ia2+4FRs7OhCuCrFYLC6kVEN03fwf11WfI4Twwy0SlCNAN0rr92w2e4Jh'
    'mH8D0YYnEglRUx2m/1y2AjeNnwghBBilGDh0OKrCteCCg2oUG9vWIhHpRN520a9fX7zw9HyMGDEMsVhcVFQEqc5oxHXdy30+3/8e'
    'TpGgHAGKlIyfSqk+VNd/r1E6PB5PiHC4iq6uq8etE++AxzkopTjhpKEIV9eCc69QDxYcAwcPQ02/42FZBjo7u3DtjeOxfOVHqK0J'
    '01Q6I23Hq9UN4/e27V1yOEWCsgMAmD59ukYIkV1dXRWG6b5p6vpn4/EEr6oK0dbWNoy/fQqy2Sx0RnH8wMGo6XscPM8DIcUASgiE'
    '4Bgw6GT07X8iTENHJpPBTbdMxDtLPkCfmrCWy+VlPu8EKMXreYf/W9EJDvnq4Jh/BBRr92Tt2rX6SSed/FtdpxdEY0keDAZYZ1cn'
    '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'
    '1+UXaL3OvzRNvbAvaL2dhSeAvUTQ3w8AgmU5L+mq8r2C1ts2+MvL4pi/8DOMv+FWiKIISRThB8+xjU1N+NEPT8cdt92MbDYLoO2Q'
    'yk5cW6HddsNm1K/ftFvttt2BIAhYWVOLZBfqDMXtvqWLPsGGNfVQdL0Q/ITA8334vo/Zj0zB8V/7KpLtbI0WzL6oZNvO25qinAuA'
    'AkB/DH6AJ4C9QjOtl1qW/QdNU85KZ3Jue05/PBZFVfUqXHndDfA8D4qyw+lPJJIYc8q38MB99yBvmm0aVzp5bVBkGRs2b8fqNRug'
    '7IW5e+0hiiKqa+uwvTHRaZW4cAaAhpVLFmFNbQ1UTQcLVGfKGCzTwoypk/GdU05uX+5hJad/QTab+SkhxEYfcPq7Ak8A3UwLrdc0'
    'Z2maev7OpvWuWbsOl111HbLZHDRNg+cFWm8qha997VhMmzIZrte9Wu+W7U2oqQu03r08y6Kl1ru906sNxihUTcOqFUuwumoZVK3w'
    'zF849BTIZnOYdN+d+OEPTu3Q7ItGwpLrejWu65w5cODAbF/SejsLTwDdSTOt1zTtB3RNuy6dyXntTesNhXRs3boNl101Htu2NSLc'
    'Sus9/NBD8MjDU0GI0M1abwora9d0eQbg7r6nIsuo3w2td+evQ6FqOuqrV6J66WdQVK30OkQgSCZTuO3mifjlOWcjkWzX7PPD4ZDo'
    'e94az5NOi0ajW/ua1ttZeALoRtgOrfdWTVPuDKb1tqv15nIGxl0zAWvXritpvaW96/2HYeYj06Hrerdqval0Fstr6gta7162QEp1'
    'hvUbsWY3td52X4dSqKqOdfWrsfzzBZCbBb8oikg0JTH+mitx+SUXBlpvm3P8qK5pIqN0S0HrJWv7otbbWXgC6CYWBgM7DcMcp6ry'
    'Q9lc3mPtDOxUZAm+7+Oq627AipXViMfjLbTeffYZgMdmzUBFZSXMdo6k3lNKWq+Rx9LqegAIdhi69nl39Z6KLGPDxi2oX7O203d+'
    'Ghz5tWn9WiyZ/xEkuaXW29jYhMsvvRgTx1+FVDrb5u+KUkoVRRGIQLKm554Zj8drgi4/HvwBPAF0AwsXLpSPI8TN5vPnKor8VLta'
    'b7CfLxCCayfcjE/mL0BFeVnJ6LMsC9FoBLNmzsCQIUO7Ves1TQtLqupKPfB7XetVZGzZth2r6hs6vdVXuPNr2L5lEz77ZB4EUSzU'
    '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'
    'wf8DBQh89nig3MoAAAAASUVORK5CYII='
)
ICON_PNG_B64 = (
    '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'
)
# Shared with the previous version to prevent two global input hooks running together.
MUTEX_NAME = 'Local\\ScreenPen.WindowOverlay.2026'
VERSION_MUTEX_NAME = f'Local\\Sketchit.Version.{APP_VERSION}'



def down(vk):
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


class InputState:
    """Pure input state machine. Only shortcut keys and annotation clicks are consumed."""
    def __init__(self, pressed=()):
        self.pressed = set(pressed)
        self.swallowed_keys = set()
        self.swallowed_buttons = set()
        self.drawing_button = None
        self.events = deque()
        self.active = False
        self.clear_combo = False
        self.settings_open = False
        self._update_mode()

    def _update_mode(self):
        held = bool(self.pressed & CTRL_KEYS) and bool(self.pressed & SHIFT_KEYS)
        alt = bool(self.pressed & ALT_KEYS)
        # Keep the overlay active/visible for the entire Ctrl+Shift chord,
        # including Alt. Alt clears ink without hiding/recreating the windows.
        active = held
        clear_combo = held and alt
        if active != self.active:
            self.active = active
            self.events.append(('active', active))
            if not active:
                self.drawing_button = None
        if clear_combo and not self.clear_combo:
            self.drawing_button = None
            self.events.append(('clear',))
        self.clear_combo = clear_combo

    def set_settings_open(self, is_open):
        self.settings_open = is_open
        self._update_mode()

    def key(self, vk, pressed):
        was_pressed = vk in self.pressed
        if pressed:
            self.pressed.add(vk)
        else:
            self.pressed.discard(vk)
        self._update_mode()
        if pressed:
            if vk in self.swallowed_keys:
                return True  # auto-repeat stays swallowed; action runs only once
            chord = (bool(self.pressed & CTRL_KEYS)
                     and bool(self.pressed & SHIFT_KEYS)
                     and not bool(self.pressed & ALT_KEYS))
            if not was_pressed and chord and vk == ord('Z'):
                self.set_settings_open(not self.settings_open)
                self.events.append(('settings', self.settings_open))
                self.swallowed_keys.add(vk)
                return True
            if not was_pressed and chord and vk in ACTION_KEYS:
                self.events.append((ACTION_KEYS[vk],))
                self.swallowed_keys.add(vk)
                return True
            if not was_pressed and vk in ALT_KEYS and self.clear_combo:
                self.swallowed_keys.add(vk)
                return True  # don't open the foreground app's Alt menu
        elif vk in self.swallowed_keys:
            self.swallowed_keys.discard(vk)
            return True
        return False

    def mouse(self, message, x, y, drawable=True):
        if message == WM_MOUSEMOVE:
            if self.active and not self.clear_combo and self.drawing_button is not None:
                self.events.append(('move', x, y))
            return False  # Windows must keep moving the actual cursor
        button = {WM_LBUTTONDOWN: 'pen', WM_LBUTTONUP: 'pen',
                  WM_RBUTTONDOWN: 'erase', WM_RBUTTONUP: 'erase'}.get(message)
        if button is None:
            return False
        if message in (WM_LBUTTONDOWN, WM_RBUTTONDOWN):
            if not self.active or not drawable:
                return button in self.swallowed_buttons
            self.swallowed_buttons.add(button)
            if self.clear_combo:
                return True  # do not start a new mark while holding the clear chord
            if self.drawing_button is None:
                self.drawing_button = button
                self.events.append(('start', button, x, y))
            return True
        # Never leak the release of an intercepted mouse press to another app,
        # even when Ctrl or Shift was released first.
        if button not in self.swallowed_buttons:
            return False
        self.swallowed_buttons.discard(button)
        if self.drawing_button == button:
            self.events.append(('end', x, y))
            self.drawing_button = None
        return True


class NativeInput(QObject):
    """Input hooks use a queued signal only when work exists, with no idle polling."""
    ready = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pending = False
        self.closed = False
        initial = [vk for vk in (0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5) if down(vk)]
        self.state = InputState(initial)
        self.error = None
        self.keyboard_hook = None
        self.mouse_hook = None
        self.keyboard_proc = HOOKPROC(self._keyboard)
        self.mouse_proc = HOOKPROC(self._mouse)
        module = kernel32.GetModuleHandleW(None)
        self.keyboard_hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self.keyboard_proc, module, 0)
        if not self.keyboard_hook:
            raise ctypes.WinError(ctypes.get_last_error())
        self.mouse_hook = user32.SetWindowsHookExW(WH_MOUSE_LL, self.mouse_proc, module, 0)
        if not self.mouse_hook:
            err = ctypes.get_last_error()
            self.close()
            raise ctypes.WinError(err)

    def schedule(self):
        # The hook runs on the GUI thread. The explicitly queued connection
        # sends painting work to the Qt event loop after the native callback returns.
        if not self.closed and not self.pending and (self.state.events or self.error is not None):
            self.pending = True
            self.ready.emit()

    def _keyboard(self, code, message, ptr):
        if code >= 0 and message in (WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP):
            try:
                event = ctypes.cast(ptr, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                swallowed = self.state.key(event.vkCode, message in (WM_KEYDOWN, WM_SYSKEYDOWN))
                self.schedule()
                if swallowed:
                    return 1
            except Exception as exc:
                self.error = exc
                self.schedule()
        return user32.CallNextHookEx(None, code, message, ptr)

    def _mouse(self, code, message, ptr):
        # Ordinary mouse motion needs no Python event conversion or rendering.
        if code >= 0 and (self.state.active or self.state.swallowed_buttons):
            try:
                event = ctypes.cast(ptr, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                drawable = True
                # A press outside the work area (e.g. on the taskbar) is
                # not a pen/eraser press. Paired releases still go through
                # the state machine so intercepted drags cannot leak.
                if self.state.active and message in (WM_LBUTTONDOWN, WM_RBUTTONDOWN):
                    drawable = self.parent().in_drawing_area(event.pt.x, event.pt.y)
                swallowed = self.state.mouse(message, event.pt.x, event.pt.y, drawable)
                self.schedule()
                if swallowed:
                    return 1
            except Exception as exc:
                self.error = exc
                self.schedule()
        return user32.CallNextHookEx(None, code, message, ptr)

    def close(self):
        self.closed = True
        self.pending = False
        self.state.events.clear()
        for attr in ('mouse_hook', 'keyboard_hook'):
            handle = getattr(self, attr, None)
            if handle:
                user32.UnhookWindowsHookEx(handle)
                setattr(self, attr, None)


def pen_pixmap(size=26, below_tip=False):
    """Muted graphite pencil, deliberately independent of the selected ink color."""
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 26.0, size / 26.0)
    if below_tip:
        # Reflect vertically so the pencil body sits BELOW the actual
        # drawing point instead of covering the preceding handwritten text.
        p.translate(0, 26)
        p.scale(1, -1)

    # Pencil silhouette. The actual drawing hotspot is the pointed nib (4,22).
    pencil = QPainterPath()
    pencil.moveTo(4, 22)
    pencil.lineTo(6.1, 15.2)
    pencil.lineTo(18.1, 3.2)
    pencil.lineTo(20.3, 2.4)
    pencil.lineTo(24, 6.1)
    pencil.lineTo(23.2, 8.2)
    pencil.lineTo(11.2, 20.2)
    pencil.closeSubpath()
    p.setPen(QPen(QColor('#d3d5d8'), 1.5, Qt.PenStyle.SolidLine,
                  Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(QColor('#34383e'))
    p.drawPath(pencil)

    # Soft gray wooden tip and a dark graphite point.
    tip = QPainterPath()
    tip.moveTo(4, 22)
    tip.lineTo(6.1, 15.2)
    tip.lineTo(11.2, 20.2)
    tip.closeSubpath()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor('#a1a3a7'))
    p.drawPath(tip)
    nib = QPainterPath()
    nib.moveTo(4, 22)
    nib.lineTo(5.1, 18.4)
    nib.lineTo(7.7, 21.0)
    nib.closeSubpath()
    p.setBrush(QColor('#24272b'))
    p.drawPath(nib)

    # Subtle barrel detail, not a bright red or blue stripe.
    p.setPen(QPen(QColor('#797e85'), 1.2, Qt.PenStyle.SolidLine,
                  Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(8.4, 15.7), QPointF(19.2, 4.9))
    p.setPen(QPen(QColor('#23262b'), 1.1))
    p.drawLine(QPointF(17.6, 3.8), QPointF(22.7, 8.9))
    p.end()
    return pix


def make_pen_cursor():
    return QCursor(pen_pixmap(20, below_tip=True), 3, 3)


def make_eraser_cursor():
    pix = QPixmap(36, 36)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor('#d3d5d8'), 3))
    p.drawEllipse(QRectF(4, 4, 28, 28))
    p.setPen(QPen(QColor('#30343a'), 1))
    p.drawEllipse(QRectF(4, 4, 28, 28))
    p.end()
    return QCursor(pix, 18, 18)


def drawing_area(screen):
    """Work area in Qt logical pixels, excluding the Windows taskbar.

    If a monitor reports its entire area as usable (e.g. an auto-hidden
    taskbar), keep a small bottom strip uncovered so the overlay is still
    not a full-monitor window.
    """
    monitor = screen.geometry()
    area = screen.availableGeometry().intersected(monitor)
    if area.isEmpty():
        area = QRect(monitor)
    if area == monitor and area.height() > 8:
        area = area.adjusted(0, 0, 0, -8)
    return area


class Overlay(QWidget):
    def __init__(self, screen, controller):
        super().__init__(None, Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool |
                         Qt.WindowType.WindowDoesNotAcceptFocus)
        self.screen_ref = screen
        self.controller = controller
        self.active = False
        self.stroke = None
        self.last = None
        self.ink = QImage()
        self.ink_bounds = QRect()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)
        self.winId()
        self.windowHandle().setScreen(screen)
        self.setGeometry(drawing_area(screen))
        # Do not allocate or show an empty ink canvas while idle.
        self._native_input(False)
        screen.geometryChanged.connect(self.reposition)
        screen.availableGeometryChanged.connect(self.reposition)

    def reposition(self, _rect=None):
        # Geometry changes include resolution, monitor placement and changes
        # to the work area reserved by the taskbar.
        area = drawing_area(self.screen_ref)
        if area == self.geometry():
            return
        if self.controller.current_overlay is self:
            self.controller.stop_stroke()
        # Preserve the ink at the same screen position if the origin moves
        # (for example, when the taskbar switches to the left/top edge).
        offset = self.geometry().topLeft() - area.topLeft()
        if not self.ink.isNull() and not offset.isNull():
            ink, bounds = self.ink, self.ink_bounds
            self.ink, self.ink_bounds = QImage(), QRect()
            self.setGeometry(area)
            self._reset_image()
            painter = QPainter(self.ink)
            painter.drawImage(QPointF(offset), ink)
            painter.end()
            self.ink_bounds = bounds.translated(offset).intersected(self.rect())
            self.update()
        else:
            self.setGeometry(area)
        self._native_input(self.active)
        self.controller.raise_settings()

    def _reset_image(self):
        dpr = self.devicePixelRatioF()
        new = QImage(max(1, round(self.width()*dpr)), max(1, round(self.height()*dpr)),
                     QImage.Format.Format_ARGB32_Premultiplied)
        new.setDevicePixelRatio(dpr)
        new.fill(Qt.GlobalColor.transparent)
        if not self.ink.isNull():
            p = QPainter(new)
            p.drawImage(QPointF(0, 0), self.ink)
            p.end()
        self.ink = new
        self.ink_bounds = self.ink_bounds.intersected(self.rect())

    def resizeEvent(self, event):
        if not self.ink.isNull():
            self._reset_image()
        super().resizeEvent(event)

    def _native_input(self, active):
        hwnd = int(self.winId())
        style = get_style(hwnd, GWL_EXSTYLE)
        style |= WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
        if active:
            style &= ~WS_EX_TRANSPARENT
        else:
            style |= WS_EX_TRANSPARENT
        ctypes.set_last_error(0)
        old = set_style(hwnd, GWL_EXSTYLE, style)
        if not old and ctypes.get_last_error():
            raise ctypes.WinError(ctypes.get_last_error())
        if not user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_FLAGS):
            raise ctypes.WinError(ctypes.get_last_error())

    def set_active(self, active):
        if self.active == active:
            return
        self.active = active
        self.finish_stroke()
        if active:
            if not self.isVisible():
                self.show()
            self.refresh_cursor()
            self.update()  # queue painting instead of synchronously repainting the entire screen
            self._native_input(True)
        else:
            self._native_input(False)
            self.unsetCursor()
            if self.ink_bounds.isEmpty():
                self.ink = QImage()
                self.hide()
            else:
                self.update()

    def refresh_cursor(self):
        if self.active:
            self.setCursor(self.controller.eraser_cursor if self.stroke == 'erase'
                           else self.controller.pen_cursor)

    def finish_stroke(self):
        self.stroke = None
        self.last = None
        if QWidget.mouseGrabber() is self:
            self.releaseMouse()
        self.refresh_cursor()

    def clear(self):
        self.finish_stroke()
        dirty = self.ink_bounds
        if dirty.isEmpty():
            return
        self.ink_bounds = QRect()
        if not self.active:
            self.ink = QImage()
            self.hide()
            return
        # Only clear the bounding region that contained ink. Keep the existing
        # canvas while Ctrl+Shift is held so the next stroke does not allocate
        # a full-screen bitmap again. Release it on returning to idle.
        if not self.ink.isNull():
            p = QPainter(self.ink)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            p.fillRect(dirty, QColor('black'))
            p.end()
        self.update(dirty)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        # A fully transparent layered-window pixel cannot receive clicks on Windows.
        # Alpha 1/255 makes the active overlay effectively invisible but interactive.
        p.fillRect(event.rect(), QColor(0, 0, 0, 1 if self.active else 0))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        if not self.ink.isNull():
            p.drawImage(QPointF(0, 0), self.ink)
        p.end()

    def draw_segment(self, start, end):
        erase = self.stroke == 'erase'
        if erase and self.ink_bounds.isEmpty():
            return
        if self.ink.isNull():
            if erase:
                return
            self._reset_image()
        width = ERASER_WIDTH if erase else self.controller.pen_width
        p = QPainter(self.ink)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if erase:
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        color = QColor('black' if erase else self.controller.color)
        if start == end:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawEllipse(end, width/2, width/2)
        else:
            p.setPen(QPen(color, width, Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawLine(start, end)
        p.end()
        dirty = QRectF(start, end).normalized().adjusted(-width, -width, width, width)
        dirty_rect = dirty.toAlignedRect().intersected(self.rect())
        if not erase:
            self.ink_bounds = self.ink_bounds.united(dirty_rect)
        self.update(dirty_rect)

    def native_point(self, x, y):
        """Map the hook's physical screen pixels to Qt logical widget pixels."""
        rect = wintypes.RECT()
        if not user32.GetWindowRect(int(self.winId()), ctypes.byref(rect)):
            return None
        if not (rect.left <= x < rect.right and rect.top <= y < rect.bottom):
            return None
        return QPointF((x - rect.left) * self.width() / max(1, rect.right - rect.left),
                       (y - rect.top) * self.height() / max(1, rect.bottom - rect.top))

    def begin(self, mode, point):
        self.stroke = mode
        self.last = point
        self.refresh_cursor()
        self.draw_segment(point, point)

    def extend(self, point):
        if self.stroke is not None and self.last is not None:
            self.draw_segment(self.last, point)
            self.last = point


class PenPreview(QWidget):
    def __init__(self, color, width, parent=None):
        super().__init__(parent)
        self.color = color
        self.pen_width = width
        self.setMinimumHeight(76)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        background = QColor('#e9edf3') if QColor(self.color).lightness() < 190 else QColor('#3b4657')
        p.setPen(QPen(QColor('#aeb7c4'), 1))
        p.setBrush(background)
        p.drawRoundedRect(rect, 12, 12)
        p.setPen(QPen(QColor(self.color), self.pen_width, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap))
        x1, x2 = rect.left() + 35, rect.right() - 35
        p.drawLine(QPointF(x1, rect.center().y()), QPointF(x2, rect.center().y()))
        p.end()


class PenSettings(QDialog):
    def __init__(self, controller):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint)
        self.controller = controller
        self.picker = None
        self.setWindowTitle(f'Sketchit v{APP_VERSION} · 펜 설정')
        self.setWindowIcon(QIcon(controller._icon()))
        self.setMinimumWidth(390)
        self.setStyleSheet("""
            QDialog { background: #f8fafc; color: #182334; }
            QLabel { color: #182334; }
            QPushButton { min-height: 34px; padding: 5px 9px; border: 1px solid #cbd5e1;
                border-radius: 7px; color: #182334; background: #ffffff; }
            QPushButton:hover { border-color: #64748b; }
            QPushButton#done { background: #2563eb; color: white; font-weight: bold; border: 0; }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        title = QLabel('펜 설정')
        title.setStyleSheet('font-size: 22px; font-weight: 700;')
        layout.addWidget(title)
        subtitle = QLabel('설정창을 열어 둔 채 화면에 직접 그려 보세요.')
        subtitle.setStyleSheet('color: #526174; font-size: 12px;')
        layout.addWidget(subtitle)

        width_row = QHBoxLayout()
        width_title = QLabel('펜 굵기')
        width_title.setStyleSheet('font-weight: bold;')
        width_row.addWidget(width_title)
        width_row.addStretch()
        self.width_label = QLabel()
        self.width_label.setStyleSheet('font-weight: bold; color: #2563eb;')
        width_row.addWidget(self.width_label)
        layout.addLayout(width_row)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(1, 20)
        self.slider.setValue(controller.pen_width)
        self.slider.setTickInterval(1)
        self.slider.valueChanged.connect(controller.set_width)
        layout.addWidget(self.slider)
        limits = QHBoxLayout()
        limits.addWidget(QLabel('1 px'))
        limits.addStretch()
        limits.addWidget(QLabel('20 px'))
        layout.addLayout(limits)

        color_title = QLabel('펜 색상')
        color_title.setStyleSheet('font-weight: bold;')
        layout.addWidget(color_title)
        palette = QGridLayout()
        palette.setSpacing(7)
        self.buttons = {}
        for i, (name, color) in enumerate(COLOR_PALETTE):
            button = QPushButton(name)
            button.setCheckable(True)
            button.setToolTip(color)
            button.clicked.connect(lambda checked=False, c=color: controller.set_color(c))
            self.buttons[color] = button
            palette.addWidget(button, i // 4, i % 4)
        layout.addLayout(palette)
        custom_row = QHBoxLayout()
        custom = QPushButton('직접 색상 선택')
        custom.clicked.connect(self.choose_custom)
        custom_row.addWidget(custom)
        custom_row.addStretch()
        self.current_color_label = QLabel()
        custom_row.addWidget(self.current_color_label)
        layout.addLayout(custom_row)

        preview_title = QLabel('판서 미리보기')
        preview_title.setStyleSheet('font-weight: bold;')
        layout.addWidget(preview_title)
        self.preview = PenPreview(controller.color, controller.pen_width, self)
        layout.addWidget(self.preview)
        done = QPushButton('완료')
        done.setObjectName('done')
        done.clicked.connect(self.accept)
        layout.addWidget(done)
        hint = QLabel('굵기를 조절한 뒤 Ctrl+Shift + 왼쪽 드래그로 바로 시험하세요. 완료는 설정창만 닫습니다.')
        hint.setWordWrap(True)
        hint.setStyleSheet('color: #526174; font-size: 11px;')
        layout.addWidget(hint)
        self.sync()

    def sync(self):
        color, width = self.controller.color, self.controller.pen_width
        self.width_label.setText(f'{width} px')
        self.current_color_label.setText(color.upper())
        self.slider.blockSignals(True)
        self.slider.setValue(width)
        self.slider.blockSignals(False)
        for c, button in self.buttons.items():
            selected = c == color
            button.setChecked(selected)
            button.setText(('✓ ' if selected else '') + dict((v, n) for n, v in COLOR_PALETTE)[c])
            foreground = '#152033' if QColor(c).lightness() > 140 else '#ffffff'
            border = '3px solid #1e293b' if selected else '1px solid #b8c2cf'
            button.setStyleSheet(f'background: {c}; color: {foreground}; border: {border}; font-weight: 600;')
        self.preview.color = color
        self.preview.pen_width = width
        self.preview.update()

    def choose_custom(self):
        if self.picker is not None:
            self.raise_color_picker(True)
            return
        picker = QColorDialog(QColor(self.controller.color), self)
        picker.setWindowTitle('펜 색상 선택')
        picker.setOption(QColorDialog.ColorDialogOption.DontUseNativeDialog, True)
        # The parent is a topmost tool window; its child also needs the topmost
        # flag or Windows can stack the parent over the selected color dialog.
        picker.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        picker.setWindowModality(Qt.WindowModality.WindowModal)
        picker.colorSelected.connect(lambda color: self.controller.set_color(color.name()))
        picker.finished.connect(lambda _: self._picker_closed(picker))
        self.picker = picker
        picker.open()
        self.raise_color_picker(True)
        # Native stacking has fully settled after the show event.
        QTimer.singleShot(0, lambda: self.raise_color_picker(True))

    def raise_color_picker(self, activate=False):
        picker = self.picker
        if picker is None or not picker.isVisible():
            return
        picker.raise_()
        user32.SetWindowPos(int(picker.winId()), HWND_TOPMOST, 0, 0, 0, 0,
                            0x0001 | 0x0002 | 0x0010)  # no size/move/activate
        if activate:
            picker.activateWindow()


    def _picker_closed(self, picker):
        if self.picker is picker:
            self.picker = None
        picker.deleteLater()

    def done(self, result):
        if self.picker is not None:
            self.picker.reject()
        super().done(result)


class StatusToast(QWidget):
    """Brief, click-through status card; never uses Windows notifications."""
    def __init__(self, app):
        super().__init__(None, Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint |
                         Qt.WindowType.WindowDoesNotAcceptFocus |
                         Qt.WindowType.WindowTransparentForInput)
        self.app = app
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        panel = QWidget(self)
        panel.setStyleSheet(
            'QWidget#statusPanel { background: #20242b; border: 1px solid #555b64; '
            'border-radius: 12px; } QLabel { color: #f5f6f8; font-size: 14px; '
            'font-weight: 600; background: transparent; }')
        panel.setObjectName('statusPanel')
        layout = QHBoxLayout(panel)
        layout.setContentsMargins(13, 7, 14, 7)
        layout.setSpacing(10)
        self.marker = QLabel()
        self.marker.setFixedSize(18, 18)
        layout.addWidget(self.marker)
        self.label = QLabel()
        layout.addWidget(self.label)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(panel)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)

    def show_status(self, message, color='#73d69c', duration=1000):
        screen = self.app.screenAt(QCursor.pos()) or self.app.primaryScreen()
        if screen is None:
            return
        self.label.setText(message)
        pix = QPixmap(18, 18)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(color), 4, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(4, 13), QPointF(14, 5))
        painter.end()
        self.marker.setPixmap(pix)
        self.adjustSize()
        # Center the status card on the monitor currently under the cursor.
        area = screen.geometry()
        self.move(area.x() + (area.width() - self.width()) // 2,
                  area.y() + (area.height() - self.height()) // 2)
        self.show()
        self.raise_()
        self.timer.start(duration)


# Updates are read-only checks of a single explicitly trusted public GitHub
# repository. Nothing is downloaded or executed until the user opts in.
MAX_UPDATE_BYTES = 2 * 1024 * 1024
UPDATE_HOST = 'https://raw.githubusercontent.com/'


def parse_repository(value):
    value = str(value).strip().rstrip('/')
    if value.lower().startswith('https://github.com/'):
        value = value[len('https://github.com/'):]
    if value.lower().endswith('.git'):
        value = value[:-4]
    if not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9_.-]{1,100}', value):
        raise ValueError('GitHub 저장소 주소를 확인해 주세요. 예: https://github.com/아이디/Sketchit')
    if value.split('/')[1] in ('.', '..'):
        raise ValueError('올바른 저장소 이름을 입력해 주세요.')
    return value


def version_key(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{1,4}(?:\.[0-9]{1,4}){1,2}', value):
        raise ValueError('잘못된 버전 정보')
    parts = tuple(int(n) for n in value.split('.'))
    return parts + (0,) * (3 - len(parts))


class NoUpdateRedirect(urllib.request.HTTPRedirectHandler):
    # No redirection to a third-party executable source.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_release_bytes(url, limit):
    if not url.startswith(UPDATE_HOST):
        raise ValueError('Unexpected update destination')
    opener = urllib.request.build_opener(NoUpdateRedirect())
    request = urllib.request.Request(url, headers={
        'User-Agent': 'Sketchit-Updater', 'Cache-Control': 'no-cache',
        'Accept': 'application/octet-stream, application/json;q=0.9',
    })
    with opener.open(request, timeout=5) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError('업데이트 파일이 너무 큽니다.')
    return data


def validate_release(manifest, payload):
    if not isinstance(manifest, dict) or manifest.get('app') != 'Sketchit' or manifest.get('protocol') != SKETCHIT_UPDATE_PROTOCOL:
        raise ValueError('스케치잇 업데이트 정보가 아닙니다.')
    version = manifest.get('version')
    version_key(version)
    digest = manifest.get('sha256')
    if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
        raise ValueError('업데이트 해시 오류')
    if type(manifest.get('size')) is not int or manifest['size'] != len(payload):
        raise ValueError('업데이트 파일 크기가 일치하지 않습니다.')
    if len(payload) > MAX_UPDATE_BYTES or hashlib.sha256(payload).hexdigest() != digest:
        raise ValueError('업데이트 파일 무결성 확인 실패')
    # Read only literal metadata. Do not import or run the downloaded script.
    tree = ast.parse(payload, filename='sketchit.pyw')
    metadata = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in ('APP_VERSION', 'SKETCHIT_UPDATE_PROTOCOL'):
                    if target.id in metadata:
                        raise ValueError('중복 업데이트 정보')
                    metadata[target.id] = ast.literal_eval(node.value)
    if metadata != {'APP_VERSION': version, 'SKETCHIT_UPDATE_PROTOCOL': SKETCHIT_UPDATE_PROTOCOL}:
        raise ValueError('버전 또는 업데이트 호환 정보가 일치하지 않습니다.')
    compile(payload, 'sketchit.pyw', 'exec')
    return version


def check_github_release(repository, fetch=fetch_release_bytes):
    root = UPDATE_HOST + parse_repository(repository) + '/main/'
    # A fresh query key prevents an earlier manifest cached by GitHub's
    # raw-content CDN from being reused across update checks.
    manifest_url = root + 'sketchit-update.json?check=' + str(time.time_ns())
    manifest = json.loads(fetch(manifest_url, 8192).decode('utf-8'))
    if not isinstance(manifest, dict) or manifest.get('app') != 'Sketchit' or manifest.get('protocol') != SKETCHIT_UPDATE_PROTOCOL:
        raise ValueError('유효한 스케치잇 업데이트 저장소가 아닙니다.')
    version = manifest.get('version')
    if version_key(version) <= version_key(APP_VERSION):
        return version, None
    size = manifest.get('size')
    if type(size) is not int or not (0 < size <= MAX_UPDATE_BYTES):
        raise ValueError('잘못된 업데이트 크기')
    # Each release uses a different immutable-by-convention filename.
    # A partially published or corrupted release fails its digest check.
    payload = fetch(root + 'releases/sketchit-' + version + '.pyw', size)
    validate_release(manifest, payload)
    return version, payload


def atomic_write(path, data):
    path = Path(path)
    with tempfile.NamedTemporaryFile(prefix=path.name + '.', suffix='.tmp',
                                     dir=path.parent, delete=False) as fp:
        temp = Path(fp.name)
        try:
            fp.write(data)
            fp.flush()
            os.fsync(fp.fileno())
        except BaseException:
            fp.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def install_release(payload):
    # The pinned shortcut always points to the same stable installed file.
    # Keep a previous version for recovery; never touch other applications.
    if not INSTALLED_SCRIPT.is_file():
        raise OSError('설치된 스케치잇 파일이 없습니다.')
    backup = APP_DIR / 'sketchit.previous.pyw'
    atomic_write(backup, INSTALLED_SCRIPT.read_bytes())
    atomic_write(INSTALLED_SCRIPT, payload)


# User-only local IPC carries activation requests, not commands or data.
ACTIVATION_SERVER = 'Sketchit.Activation.2026'


def signal_running_instance():
    client = QLocalSocket()
    client.connectToServer(ACTIVATION_SERVER)
    if client.waitForConnected(500):
        # The connection itself is the activation request.
        client.disconnectFromServer()
        return True
    client.abort()
    return False


class Controller(QObject):
    release_checked = Signal(object)

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.closing = False
        self.toast = StatusToast(app)
        self.prefs = QSettings()
        self.update_repo = str(self.prefs.value('updates/repository', ''))
        self.update_checking = False
        self.update_last_check = 0.0
        self.pending_release = None
        self.restart_after_update = False
        self.updated_on_launch = '--updated' in sys.argv
        self.release_checked.connect(self._release_result, Qt.ConnectionType.QueuedConnection)
        saved_color = QColor(str(self.prefs.value('pen/color', RED)))
        self.color = saved_color.name() if saved_color.isValid() else RED
        # Every fresh app launch starts at 3 px. Changes last for this session.
        self.pen_width = PEN_WIDTH
        self.settings = None
        self.pen_cursor = make_pen_cursor()
        self.eraser_cursor = make_eraser_cursor()
        self.overlays = {}
        self.drawing_mode = None
        self.current_overlay = None
        self.input = NativeInput(self)
        self.app.aboutToQuit.connect(self.input.close)
        self.tray = QSystemTrayIcon(QIcon(self._icon()), app)
        self.menu = QMenu()
        self.menu.addAction('펜 설정  (Ctrl+Shift+Z)', self.toggle_settings)
        self.menu.addSeparator()
        self.menu.addAction('빨간 펜  (Ctrl+Shift+X)', lambda: self.set_color(RED, announce=True))
        self.menu.addAction('파란 펜  (Ctrl+Shift+C)', lambda: self.set_color(BLUE, announce=True))
        self.menu.addSeparator()
        self.menu.addAction('전체 지우기  (Ctrl+Shift+Alt)', self.clear)
        self.menu.addSeparator()
        self.update_menu = self.menu.addMenu('자동 업데이트')
        self.update_menu.addAction('GitHub 저장소 연결…', self.connect_updates)
        self.update_menu.addAction('최신 버전 확인', lambda: self.check_updates(manual=True))
        self.apply_update_action = self.update_menu.addAction('업데이트 적용 후 재시작', self.apply_pending_update)
        self.apply_update_action.setEnabled(False)
        self.update_menu.addAction('자동 업데이트 끄기', self.disconnect_updates)
        self.menu.addAction('종료', self.quit)
        self.tray.setContextMenu(self.menu)
        self.tray.setToolTip(f'Sketchit v{APP_VERSION} | Ctrl+Shift+Z: 펜 설정')
        self.tray.activated.connect(self.tray_activated)
        self.tray.show()
        for screen in app.screens():
            self.add_screen(screen)
        app.screenAdded.connect(self.add_screen)
        app.screenRemoved.connect(self.remove_screen)
        self.input.ready.connect(self.process_input, Qt.ConnectionType.QueuedConnection)
        self.input.pending = False  # drain any input received during initialization
        self.input.schedule()
        self.activation_server = QLocalServer(self)
        self.activation_server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.activation_server.newConnection.connect(self._activation_requested)
        self.activation_server.listen(ACTIVATION_SERVER)
        QTimer.singleShot(0, self.show_activation)
        QTimer.singleShot(350, self.check_updates)

    def _activation_requested(self):
        while self.activation_server.hasPendingConnections():
            client = self.activation_server.nextPendingConnection()
            if client is not None:
                client.abort()
                client.deleteLater()
        self.show_activation()
        self.check_updates()

    def show_activation(self):
        if not self.closing:
            if self.updated_on_launch:
                self.updated_on_launch = False
                self.toast.show_status(f'Sketchit v{APP_VERSION} 업데이트 완료', duration=1800)
            else:
                self.toast.show_status('Sketchit 활성화', duration=1500)

    def connect_updates(self):
        if '--portable' in sys.argv or not INSTALLED_SCRIPT.is_file():
            QMessageBox.information(None, 'Sketchit', '설치 후 자동 업데이트를 연결할 수 있어요.')
            return
        repo, ok = QInputDialog.getText(None, 'Sketchit 자동 업데이트',
            '공개 GitHub 저장소 주소를 입력하세요.', text=self.update_repo or DEFAULT_UPDATE_REPO)
        if not ok:
            return
        try:
            repo = parse_repository(repo)
        except ValueError as exc:
            QMessageBox.warning(None, 'Sketchit', str(exc))
            return
        approved = QMessageBox.question(None, 'GitHub 자동 업데이트 연결',
            f'이 저장소를 신뢰하고 자동 업데이트를 사용할까요?\n\nhttps://github.com/{repo}\n\n'
            '해당 저장소의 수정 권한이 있는 사람이 배포한 코드를 PC에서 실행하게 됩니다. '
            '반드시 본인 또는 신뢰하는 개발자의 공식 저장소만 연결하세요.\n'
            '저장소 연결 후에는 업데이트를 자동으로 확인하고, 판서 중이 아니면 적용합니다. '
            '언제든 트레이 메뉴에서 끌 수 있습니다.',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if approved != QMessageBox.StandardButton.Yes:
            return
        self.update_repo = repo
        self.prefs.setValue('updates/repository', repo)
        self.prefs.sync()
        self.pending_release = None
        self.apply_update_action.setEnabled(False)
        self.update_last_check = 0.0
        self.check_updates(manual=True)

    def disconnect_updates(self):
        self.update_repo = ''
        self.prefs.remove('updates/repository')
        self.prefs.sync()
        self.pending_release = None
        self.apply_update_action.setEnabled(False)
        self.toast.show_status('자동 업데이트 꺼짐', duration=1400)

    def check_updates(self, manual=False):
        if self.closing or self.update_checking:
            return
        if '--portable' in sys.argv or not INSTALLED_SCRIPT.is_file():
            if manual:
                self.toast.show_status('설치 후 업데이트 가능', duration=1500)
            return
        if not self.update_repo:
            if manual:
                self.connect_updates()
            return
        if self.pending_release is not None:
            self._maybe_apply_update()
            return
        if not manual and time.monotonic() - self.update_last_check < 60 and self.update_last_check:
            return
        self.update_last_check = time.monotonic()
        self.update_checking = True
        repository = self.update_repo
        if manual:
            self.toast.show_status('업데이트 확인 중', duration=1500)
        signal = self.release_checked

        def worker():
            # Never block the GUI or the keyboard/mouse hooks on the network.
            try:
                result = (repository, manual, check_github_release(repository), None)
            except Exception as exc:
                result = (repository, manual, None, str(exc))
            try:
                signal.emit(result)
            except RuntimeError:
                pass  # application has already closed

        threading.Thread(target=worker, name='SketchitUpdateCheck', daemon=True).start()

    @Slot(object)
    def _release_result(self, result):
        self.update_checking = False
        repository, manual, release, error = result
        if self.closing:
            return
        if self.update_repo != repository:
            self.check_updates()
            return
        if error:
            if manual:
                self.toast.show_status('업데이트 확인 실패', '#e7ae61', 1800)
            return  # network failure never prevents drawing or startup
        if release[1] is None:
            if manual:
                server_version = release[0]
                if version_key(server_version) == version_key(APP_VERSION):
                    self.toast.show_status(f'최신 버전 v{APP_VERSION}', duration=1700)
                else:
                    self.toast.show_status(f'현재 v{APP_VERSION} · 배포 v{server_version}', duration=2000)
            return
        self.pending_release = release
        self.apply_update_action.setEnabled(True)
        self._maybe_apply_update()

    def _busy_for_update(self):
        return (self.settings is not None or self.input.state.active
                or self.drawing_mode is not None
                or any(not overlay.ink_bounds.isEmpty() for overlay in self.overlays.values()))

    def _maybe_apply_update(self):
        if self.pending_release is None or self.closing:
            return
        if self._busy_for_update():
            self.toast.show_status(f'v{self.pending_release[0]} 업데이트 준비', duration=1800)
            return  # do not erase the user's current annotations or close settings
        self.apply_pending_update()

    def apply_pending_update(self):
        if self.pending_release is None or self.closing:
            return
        if self._busy_for_update():
            accepted = QMessageBox.question(None, 'Sketchit 업데이트',
                '업데이트를 적용하면 현재 판서 내용이 지워지고 스케치잇이 재시작됩니다. 진행할까요?',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if accepted != QMessageBox.StandardButton.Yes:
                return
        version, payload = self.pending_release
        try:
            if pythonw_path() is None:
                raise OSError('pythonw.exe를 찾을 수 없습니다.')
            install_release(payload)
        except OSError as exc:
            QMessageBox.warning(None, 'Sketchit 업데이트', '업데이트 파일을 설치하지 못했습니다. 기존 버전을 계속 사용합니다.\n' + str(exc))
            return
        self.pending_release = None
        self.apply_update_action.setEnabled(False)
        self.restart_after_update = True
        self.quit()

    @staticmethod
    def _icon():
        icon = QPixmap()
        if icon.loadFromData(base64.b64decode(ICON_PNG_B64)):
            return icon
        return pen_pixmap(48)

    def add_screen(self, screen):
        self.overlays[screen] = Overlay(screen, self)
        self.overlays[screen].set_active(self.input.state.active)
        self.raise_settings()

    def remove_screen(self, screen):
        overlay = self.overlays.pop(screen, None)
        if overlay:
            if overlay is self.current_overlay:
                self.current_overlay = None
            overlay.close()
            overlay.deleteLater()

    def tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.toggle_settings()
        elif reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.show_activation()

    def toggle_settings(self):
        self.show_settings(self.settings is None)

    def show_settings(self, show):
        if not show:
            if self.settings is not None:
                self.settings.reject()
            else:
                self.input.state.set_settings_open(False)
            return
        self.input.state.set_settings_open(True)
        # Non-modal dialog: do not suspend the overlay or a test stroke.
        if self.settings is None:
            dialog = PenSettings(self)
            self.settings = dialog
            dialog.finished.connect(lambda _: self.settings_closed(dialog))
            dialog.show()
            screen = self.app.screenAt(QCursor.pos()) or self.app.primaryScreen()
            if screen is not None:
                area = screen.availableGeometry()
                # Leave the main workspace free for live test strokes.
                x = max(area.left(), area.right() - dialog.width() - 16)
                y = max(area.top(), area.top() + 16 if dialog.height() + 32 <= area.height() else area.top())
                dialog.move(x, y)
        self.raise_settings()
        self.settings.activateWindow()

    def raise_settings(self):
        # Native overlay windows are also topmost. Keep the controls readable
        # when the annotation overlay is turned on or off.
        if self.settings is not None:
            if self.settings.picker is not None and self.settings.picker.isVisible():
                self.settings.raise_color_picker()
            else:
                self.settings.raise_()
        if self.toast.isVisible():
            self.toast.raise_()

    def settings_closed(self, dialog):
        if self.settings is dialog:
            self.settings = None
            self.input.state.set_settings_open(False)
        dialog.deleteLater()

    def set_color(self, color, announce=False):
        qcolor = QColor(color)
        if not qcolor.isValid():
            return
        self.color = qcolor.name()
        self.prefs.setValue('pen/color', self.color)
        for overlay in self.overlays.values():
            overlay.refresh_cursor()
        if self.settings is not None:
            self.settings.sync()
        self.tray.setToolTip(f'Sketchit v{APP_VERSION} | {self.color.upper()} · {self.pen_width} px')
        if announce:
            message = '빨간펜' if self.color == RED else '파란펜' if self.color == BLUE else '펜 색상 변경'
            self.toast.show_status(message, self.color, 950)

    def set_width(self, width):
        self.pen_width = max(1, min(20, int(width)))
        if self.settings is not None:
            self.settings.sync()
        self.tray.setToolTip(f'Sketchit v{APP_VERSION} | {self.color.upper()} · {self.pen_width} px')

    def clear(self):
        self.stop_stroke()
        for overlay in self.overlays.values():
            overlay.clear()

    def stop_stroke(self):
        if self.current_overlay is not None:
            self.current_overlay.finish_stroke()
        self.current_overlay = None
        self.drawing_mode = None

    def in_drawing_area(self, x, y):
        # The native-point mapping uses the actual shortened window bounds,
        # including mixed-DPI and negative-position monitors.
        return any(overlay.native_point(x, y) is not None
                   for overlay in self.overlays.values())

    def stroke_at(self, x, y):
        if self.drawing_mode is None:
            return
        for overlay in self.overlays.values():
            point = overlay.native_point(x, y)
            if point is None:
                continue
            if overlay is not self.current_overlay:
                if self.current_overlay is not None:
                    self.current_overlay.finish_stroke()
                self.current_overlay = overlay
                overlay.begin(self.drawing_mode, point)
            else:
                overlay.extend(point)
            return
        if self.current_overlay is not None:
            self.current_overlay.finish_stroke()
            self.current_overlay = None

    @Slot()
    def process_input(self):
        if self.closing:
            return
        try:
            self._drain_input()
        except Exception as exc:
            self.input.close()
            self.quit()
            QMessageBox.critical(None, 'Sketchit', '판서 중 오류: ' + str(exc))
        finally:
            self.input.pending = False
            self.input.schedule()

    def _drain_input(self):
        if self.input.error is not None:
            error = self.input.error
            self.quit()
            user32.MessageBoxW(None, '입력 감지 오류: ' + str(error), 'Sketchit', 0x10)
            return
        events = self.input.state.events
        while events:
            event = events.popleft()
            action = event[0]
            if action == 'active':
                if not event[1]:
                    self.stop_stroke()
                for overlay in self.overlays.values():
                    overlay.set_active(event[1])
                self.raise_settings()
            elif action == 'settings':
                self.show_settings(event[1])
            elif action == 'clear':
                self.clear()
            elif action == 'red':
                self.set_color(RED, announce=True)
            elif action == 'blue':
                self.set_color(BLUE, announce=True)
            elif action == 'start':
                self.stop_stroke()
                self.drawing_mode = event[1]
                self.stroke_at(event[2], event[3])
            elif action == 'move':
                self.stroke_at(event[1], event[2])
            elif action == 'end':
                self.stroke_at(event[1], event[2])
                self.stop_stroke()

    def quit(self):
        if self.closing:
            return
        self.closing = True
        self.activation_server.close()
        self.toast.close()
        self.input.close()
        if self.settings is not None:
            self.settings.reject()
        self.stop_stroke()
        for overlay in self.overlays.values():
            overlay.set_active(False)
            overlay.close()
        self.tray.hide()
        self.app.quit()



def pythonw_path():
    executable = Path(sys.executable)
    if executable.name.lower() == 'pythonw.exe':
        return executable
    candidate = executable.with_name('pythonw.exe')
    if candidate.is_file():
        return candidate
    found = shutil.which('pythonw.exe')
    return Path(found) if found else None


def install_program():
    """Keep the app and icon in LocalAppData and make a per-user Start shortcut."""
    gui_python = pythonw_path()
    if gui_python is None:
        raise RuntimeError('pythonw.exe를 찾지 못했습니다. Python 설치를 확인해 주세요.')
    APP_DIR.mkdir(parents=True, exist_ok=True)
    source = Path(__file__).resolve()
    if source != INSTALLED_SCRIPT.resolve():
        shutil.copy2(source, INSTALLED_SCRIPT)
    icon_path = APP_DIR / ICON_FILE_NAME
    # Directly write a standard multi-resolution ICO. No optional Qt ICO
    # writer or separate image file is required on the user's computer.
    icon_path.write_bytes(base64.b64decode(ICON_ICO_B64, validate=True))
    legacy_script = APP_DIR.parent / 'ScreenPen' / 'ScreenPen.pyw'
    env = dict(os.environ)
    env.update({
        'SKETCHIT_TARGET': str(gui_python),
        'SKETCHIT_SCRIPT': str(INSTALLED_SCRIPT),
        'SKETCHIT_DIR': str(APP_DIR),
        'SKETCHIT_ICON': str(icon_path),
        'SKETCHIT_LEGACY_SCRIPT': str(legacy_script),
    })
    command = r"""
$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false) } catch {}
$shell = New-Object -ComObject WScript.Shell
$programs = $shell.SpecialFolders.Item('Programs')
$path = Join-Path $programs 'Sketchit.lnk'
$link = $shell.CreateShortcut($path)
$link.TargetPath = $env:SKETCHIT_TARGET
$link.Arguments = '"' + $env:SKETCHIT_SCRIPT + '"'
$link.WorkingDirectory = $env:SKETCHIT_DIR
$link.IconLocation = $env:SKETCHIT_ICON + ',0'
$link.Description = 'Sketchit - 화면 판서'
$link.Save()
if (!(Test-Path -LiteralPath $path)) { throw 'Start shortcut was not created.' }
Write-Output ('SKETCHIT_UPDATED:' + $path)

# Update only existing taskbar files referring exactly to this app's known
# installed script, never unrelated pins or the taskbar's registry state.
if ($env:APPDATA) {
    $pinnedDir = Join-Path $env:APPDATA 'Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar'
    if (Test-Path -LiteralPath $pinnedDir) {
        foreach ($file in @(Get-ChildItem -LiteralPath $pinnedDir -Filter '*.lnk' -File -ErrorAction SilentlyContinue)) {
            try {
                $pin = $shell.CreateShortcut($file.FullName)
                $targetName = [IO.Path]::GetFileName($pin.TargetPath)
                $argument = $pin.Arguments.Trim().Trim('"')
                $knownScript = (($argument -ieq $env:SKETCHIT_SCRIPT) -or ($argument -ieq $env:SKETCHIT_LEGACY_SCRIPT))
                if ($knownScript -and ($targetName -in @('pythonw.exe','python.exe','pyw.exe','py.exe'))) {
                    $pin.TargetPath = $env:SKETCHIT_TARGET
                    $pin.Arguments = '"' + $env:SKETCHIT_SCRIPT + '"'
                    $pin.WorkingDirectory = $env:SKETCHIT_DIR
                    $pin.IconLocation = $env:SKETCHIT_ICON + ',0'
                    $pin.Description = 'Sketchit - 화면 판서'
                    $pin.Save()
                    Write-Output ('SKETCHIT_UPDATED:' + $file.FullName)
                }
            } catch {
                # Windows may protect a pinned shortcut. The fresh Start
                # shortcut still works and can be pinned manually.
            }
        }
    }
}
"""
    windows = Path(os.environ.get('SystemRoot', r'C:\Windows'))
    powershell = windows / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'
    result = subprocess.run(
        [str(powershell), '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', command],
        env=env, check=True, capture_output=True, timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    # Ask Explorer to refresh only links actually written by the installer.
    # Do not restart Explorer or reset Windows' entire icon cache.
    output = getattr(result, 'stdout', b'').decode('utf-8-sig', errors='replace')
    try:
        shell32 = ctypes.WinDLL('shell32', use_last_error=True)
        notify = shell32.SHChangeNotify
        notify.argtypes = [ctypes.c_long, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p]
        notify.restype = None
        for line in output.splitlines():
            if not line.startswith('SKETCHIT_UPDATED:'):
                continue
            path = line[len('SKETCHIT_UPDATED:'):]
            if Path(path).suffix.lower() == '.lnk':
                pointer = ctypes.c_wchar_p(path)
                notify(0x00002000, 0x0005, ctypes.cast(pointer, ctypes.c_void_p), None)
    except (OSError, AttributeError):
        pass
    return gui_python


def is_installed_launch():
    return Path(__file__).resolve() == INSTALLED_SCRIPT.resolve()


def ensure_installed():
    if is_installed_launch() or '--portable' in sys.argv:
        return
    # Opening the downloaded script upgrades the stable copy and its shortcut
    # directly. Normal pinned launches never show an installation confirmation.
    try:
        install_program()
    except Exception as exc:
        QMessageBox.warning(None, 'Sketchit 설치', '시작 메뉴 바로가기를 설치하지 못했습니다. '
                            '현재 파일에서 실행합니다.\n\n' + str(exc))


def claim_single_instance():
    ctypes.set_last_error(0)
    mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    error = ctypes.get_last_error()
    if not mutex:
        QMessageBox.critical(None, 'Sketchit', '프로그램 실행 상태를 확인하지 못했습니다.')
        return None
    if error != 183:
        version_marker = kernel32.CreateMutexW(None, False, VERSION_MUTEX_NAME)
        if not version_marker:
            kernel32.CloseHandle(mutex)
            QMessageBox.critical(None, 'Sketchit', '실행 버전을 등록하지 못했습니다.')
            return None
        return (mutex, version_marker)
    kernel32.CloseHandle(mutex)
    same_version = kernel32.OpenMutexW(0x00100000, False, VERSION_MUTEX_NAME)  # SYNCHRONIZE
    if same_version:
        kernel32.CloseHandle(same_version)
        if not signal_running_instance():
            # Even if the local IPC endpoint is unavailable, the same-version
            # mutex proves another instance is running. Show a standalone
            # non-activating confirmation without installing input hooks.
            app = QApplication.instance()
            toast = StatusToast(app)
            toast.show_status('Sketchit 활성화', duration=1500)
            QTimer.singleShot(1550, app.quit)
            app.exec()
            toast.close()
        return None  # only one instance ever installs input hooks
    if not is_installed_launch() and '--portable' not in sys.argv:
        # This is an explicit downloaded update, not a routine pinned launch.
        # Never disrupt the currently running overlay or kill another process.
        QMessageBox.information(
            None, f'Sketchit v{APP_VERSION} 업데이트',
            '이전 프로그램이 실행 중입니다. 트레이의 펜 아이콘을 우클릭하여 종료한 뒤 '
            '다운로드한 최신 파일을 한 번 더 실행하면 됩니다.',
        )
    # A different running version must be exited before installing a new one.
    return None


def main():
    # If opened via a console Python, relaunch using the GUI interpreter.
    if Path(sys.executable).name.lower() != 'pythonw.exe' and '--background' not in sys.argv:
        gui_python = pythonw_path()
        if gui_python is not None:
            try:
                subprocess.Popen([str(gui_python), str(Path(__file__).resolve()), '--background',
                                  *sys.argv[1:]], creationflags=subprocess.CREATE_NO_WINDOW)
                return 0
            except OSError:
                pass
    app = QApplication(sys.argv)
    app.setOrganizationName('Sketchit')
    app.setApplicationName('Sketchit')
    app.setWindowIcon(QIcon(Controller._icon()))
    app.setQuitOnLastWindowClosed(False)
    # Claim the lock before installing, not after. The previous program's
    # shared mutex catches the old Screen Pen title shown in the screenshot.
    mutexes = claim_single_instance()
    if not mutexes:
        return 0
    try:
        ensure_installed()
        try:
            controller = Controller(app)
        except Exception as exc:
            QMessageBox.critical(None, 'Sketchit', '시작할 수 없습니다: ' + str(exc))
            return 1
        try:
            result = app.exec()
        finally:
            controller.input.close()
            controller.prefs.sync()
    finally:
        for handle in reversed(mutexes):
            kernel32.CloseHandle(handle)
    if controller.restart_after_update:
        try:
            gui_python = pythonw_path()
            if gui_python is None:
                raise OSError('pythonw.exe를 찾지 못했습니다.')
            subprocess.Popen([str(gui_python), str(INSTALLED_SCRIPT), '--background', '--updated'],
                             creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as exc:
            QMessageBox.warning(None, 'Sketchit', '업데이트는 설치되었습니다. 작업표시줄에서 다시 실행해 주세요.\n' + str(exc))
    return result


if __name__ == '__main__':
    sys.exit(main())
