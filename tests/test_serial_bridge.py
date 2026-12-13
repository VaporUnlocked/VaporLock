"""Output setup and bridge checks against an in-memory serial port."""
import json
import sys
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ui'))
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication
from test_control_desk import control_desk
import serial_bridge as bridge


class RecordingPort(QObject):
    readyRead = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.opened = False
        self.busy = False
        self.writes = []
        self.buffer = b''

    def setPortName(self, name): self.name = name
    def portName(self): return self.name
    def setReadBufferSize(self, size): self.size = size
    def setBaudRate(self, baud): self.baud = baud; return True
    def open(self, mode): self.opened = not self.busy; return self.opened
    def isOpen(self): return self.opened
    def setDataTerminalReady(self, value): self.dtr = value
    def clear(self): self.buffer = b''
    def close(self): self.opened = False
    def errorString(self): return 'Port busy'
    def write(self, value): self.writes.append(value); return len(value)
    def readAll(self): return self.buffer
    def reply(self, value): self.buffer = value; self.readyRead.emit()


class SerialBridgeTests(unittest.TestCase):
    def test_discovery_and_normalization_without_opening_ports(self):
        self.assertEqual(bridge.port_name(r'\\.\com257'), 'COM257')
        for value in ('', 'COM0', 'COM65536', 'COM1x', 'COM1\\extra', r'\\.\pipe\COM1'):
            self.assertEqual(bridge.port_name(value), '')
        def info(name):
            return SimpleNamespace(portName=lambda: name, description=lambda: 'USB')
        with patch.object(bridge, 'QSerialPortInfo') as devices, patch.object(bridge, 'QSerialPort') as port:
            devices.availablePorts.return_value = [info('COM12'), info('COM3'), info('com003'), info('invalid')]
            self.assertEqual(bridge.serial_choices(), [('COM3 · USB', 'COM3'), ('COM12 · USB', 'COM12')])
            port.assert_not_called()

    def test_fragmented_reply_timeout_and_busy_port_never_move(self):
        app = QApplication.instance() or QApplication([])
        with patch.object(bridge, 'QSerialPort', RecordingPort):
            check = bridge.BridgeCheck(app)
        results = []
        check.finished.connect(lambda ok, msg: results.append((ok, msg)))
        check.start('COM5', 115200)
        port = check.port
        self.assertTrue(port.opened and port.dtr)
        port.reply(b'VLMB READY 2\nVLMB RE')
        self.assertFalse(results)
        port.reply(b'ADY 1\r\n')
        self.assertTrue(results[-1][0])
        self.assertFalse(port.opened or check.timer.isActive())
        check.start('COM7', 115200)
        for _ in range(6):
            check.timer.timeout.emit()
        self.assertFalse(results[-1][0] or port.opened or check.timer.isActive())
        port.busy = True
        check.start('COM8', 115200)
        self.assertIn('Port busy', results[-1][1])
        self.assertEqual(port.writes, [b'VLMB HELLO 1\n'] * 7)
        self.assertEqual(len(results), 3)
        port.busy = False
        check.start('COM9', 1200)
        self.assertIn('115200', results[-1][1])
        self.assertFalse(port.opened)
        check.start('COM9', 115200)
        check.cancel()
        check.timer.timeout.emit()
        self.assertEqual(len(port.writes), 8)
        self.assertFalse(port.opened or check.timer.isActive())
        check.deleteLater()

    def test_output_page_roundtrip_and_explicit_probe(self):
        with tempfile.TemporaryDirectory() as tmp, control_desk(Path(tmp)) as (app, center):
            center.show_page('settings208.output')
            app.processEvents()
            owner = center._settings208_pages
            page = owner.pages['settings208.output']
            select = owner.control('output_transport')
            for wire in ('makcu-v1', 'makcu-v2', 'kmbox-net', 'kmbox-a', 'serial-hid-bridge'):
                select.setCurrentIndex(select.findData(wire))
                self.assertEqual(center.session_settings().output_transport, wire)
                if wire != 'serial-hid-bridge':
                    page.check_bridge()
                    self.assertFalse(hasattr(page, 'bridge_check'))
                    owner.close_choices()
            with patch.object(bridge, 'serial_choices', return_value=[('COM312 · USB', 'COM312')]), \
                    patch.object(owner, 'open_choices') as menu:
                page.choose_serial_port()
                menu.call_args.args[-1]('COM312')
            self.assertEqual(center.settings.hardware_serial_port, 'COM312')
            baud = owner.control('hardware_serial_baud')
            baud.spin.setValue(4_000_000)
            restored = center.prepare_profile_bytes(json.dumps(asdict(center.settings)).encode())
            self.assertEqual((restored.hardware_serial_port, restored.hardware_serial_baud, restored.output_transport),
                             ('COM312', 4_000_000, 'serial-hid-bridge'))
            baud.spin.setValue(115200)
            with patch.object(bridge, 'QSerialPort', RecordingPort):
                page.check_bridge()
                page.check_bridge()
                check = page.bridge_check
                self.assertEqual(check.port.writes, [b'VLMB HELLO 1\n'])
                check.port.reply(b'VLMB READY 1\n')
                self.assertFalse(check.active)
                self.assertIn('COM312', owner._notice)
                owner.close_choices()
            center.session_mode = 'observe'
            self.assertEqual(center.session_settings().output_transport, 'mouse')
            self.assertFalse(center.session_settings().movement_enabled)
            self.assertEqual(center.settings.output_transport, 'serial-hid-bridge')
