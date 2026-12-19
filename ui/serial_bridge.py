"""Explicit, non-moving USB bridge checks. Discovery never opens a port."""
from __future__ import annotations

import re

from PySide6.QtCore import QIODevice, QObject, QTimer, Signal
from PySide6.QtSerialPort import QSerialPort, QSerialPortInfo


def port_name(value):
    match = re.fullmatch(r'(?:\\\\\.\\)?COM([0-9]{1,5})', value.strip(), re.I | re.ASCII)
    if match and 1 <= int(match[1]) <= 65535:
        return f'COM{int(match[1])}'
    return ''


def serial_choices():
    ports = {}
    for info in QSerialPortInfo.availablePorts():
        name = port_name(info.portName())
        if name:
            ports[name] = info.description().strip()
    return [(f'{name} · {ports[name]}' if ports[name] else name, name)
            for name in sorted(ports, key=lambda port: int(port[3:]))]


class BridgeCheck(QObject):
    """Query only the requested COM port. No movement, model or session needed."""
    finished = Signal(bool, str)

    def __init__(self, parent):
        super().__init__(parent)
        self.port = QSerialPort(self)
        self.port.setReadBufferSize(256)
        self.port.readyRead.connect(self._read)
        self.timer = QTimer(self)
        self.timer.setInterval(350)
        self.timer.timeout.connect(self._send)
        self.attempts = 0
        self.pending = bytearray()
        self.active = False

    def start(self, name, baud):
        if self.active:
            return
        self.active = True
        self.attempts = 0
        self.pending.clear()
        name = port_name(name)
        if not name or not 1200 <= baud <= 4_000_000:
            self._end(False, 'Choose a COM port and a valid baud rate first.')
            return
        if baud == 1200:
            # A 1200-baud open/close can restart USB development boards in
            # their bootloader. Never do this as part of a diagnostic.
            self._end(False, 'Set the USB bridge to 115200 baud before checking it.')
            return
        self.port.setPortName(name)
        if not self.port.setBaudRate(baud) or not self.port.open(QIODevice.OpenModeFlag.ReadWrite):
            self._end(False, f'{name} could not open. {self.port.errorString()}')
            return
        self.port.setDataTerminalReady(True)
        self.port.clear()
        self.timer.start()
        self._send()

    def cancel(self):
        self.timer.stop()
        self.active = False
        if self.port.isOpen():
            self.port.close()

    def _send(self):
        if not self.active:
            return
        if self.attempts >= 6:
            self._end(False, 'No bridge reply. Check the port and firmware in hardware/README.md.')
            return
        self.attempts += 1
        request = b'VLMB HELLO 1\n'
        if self.port.write(request) != len(request):
            self._end(False, 'Bridge check write failed. ' + self.port.errorString())

    def _read(self):
        if not self.active:
            return
        self.pending.extend(bytes(self.port.readAll()))
        while b'\n' in self.pending:
            line, _, self.pending = self.pending.partition(b'\n')
            if line in (b'VLMB READY 1', b'VLMB READY 1\r'):
                self._end(True, f'{self.port.portName()} replied with VaporLock bridge protocol 1.')
                return
        if len(self.pending) > 256:
            self._end(False, 'Unexpected serial data. Check the selected bridge port.')

    def _end(self, success, message):
        self.cancel()
        self.finished.emit(success, message)
