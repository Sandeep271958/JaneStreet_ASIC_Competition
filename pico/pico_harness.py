"""
MicroPython Bring-Up & Interactive Test Harness for Tiny Tapeout Demo Board RP2350.

Usage on Tiny Tapeout Commander WebSerial / RP2350 REPL:
  >>> import pico_harness as asic
  >>> asic.run_self_test()
  >>> asic.configure_uart_115200()
"""

from machine import Pin, SPI
import time


class ProtocolEmulatorHost:
    """MicroPython SPI Host Controller for tt_um_sandeep271958_uplse."""

    REG_SYS_CTRL = 0x00
    REG_SYS_STATUS = 0x01
    REG_CORE0_DIV_INT = 0x02
    REG_CORE0_DIV_FRAC = 0x03
    REG_CORE1_DIV_INT = 0x04
    REG_CORE1_DIV_FRAC = 0x05
    REG_CORE0_PLSE_LINE = 0x06
    REG_CORE0_PLSE_POLY = 0x07
    REG_CORE0_PLSE_INIT = 0x08
    REG_CORE0_PLSE_CTRL = 0x09
    REG_CORE0_PLSE_FILT = 0x0A
    REG_XBAR_CTRL = 0x11
    REG_CORE0_TX_FIFO = 0x12
    REG_CORE0_RX_FIFO = 0x13
    REG_CORE1_TX_FIFO = 0x14
    REG_CORE1_RX_FIFO = 0x15
    REG_CORE0_EXEC_CTRL = 0x16
    REG_CORE0_SHIFT_CTRL = 0x17
    REG_CORE0_PIN_BASE = 0x18
    REG_CORE0_PIN_SIDE = 0x19
    REG_CORE0_PIN_WIDTH = 0x1A
    REG_CORE1_EXEC_CTRL = 0x1B
    REG_CORE1_SHIFT_CTRL = 0x1C
    REG_CORE1_PIN_BASE = 0x1D
    REG_CORE1_PIN_SIDE = 0x1E
    REG_CORE1_PIN_WIDTH = 0x1F
    REG_IRQ_FLAGS = 0x20
    REG_CORE0_CRC_VAL = 0x21

    def __init__(self, spi_id=0, cs_pin=17, sck_pin=18, mosi_pin=19, miso_pin=16, rst_pin=20, baud=5_000_000):
        self.cs = Pin(cs_pin, Pin.OUT, value=1)
        self.rst_n = Pin(rst_pin, Pin.OUT, value=1)
        self.spi = SPI(
            spi_id,
            baudrate=baud,
            polarity=0,
            phase=0,
            bits=8,
            firstbit=SPI.MSB,
            sck=Pin(sck_pin),
            mosi=Pin(mosi_pin),
            miso=Pin(miso_pin),
        )
        self.reset_asic()

    def reset_asic(self):
        self.rst_n.value(0)
        time.sleep_us(10)
        self.rst_n.value(1)

    def write_reg8(self, addr: int, val: int):
        self.cs.value(0)
        self.spi.write(bytes([0x40 | (addr & 0x3F), val & 0xFF]))
        self.cs.value(1)

    def write_reg16(self, addr: int, val: int):
        self.cs.value(0)
        self.spi.write(bytes([0x40 | (addr & 0x3F), val & 0xFF, (val >> 8) & 0xFF]))
        self.cs.value(1)

    def read_reg8(self, addr: int) -> int:
        rx = bytearray(2)
        self.cs.value(0)
        self.spi.write_readinto(bytes([addr & 0x3F, 0x00]), rx)
        self.cs.value(1)
        return rx[1]

    def read_reg16(self, addr: int) -> int:
        rx = bytearray(3)
        self.cs.value(0)
        self.spi.write_readinto(bytes([addr & 0x3F, 0x00, 0x00]), rx)
        self.cs.value(1)
        return rx[1] | (rx[2] << 8)

    def load_program(self, core_id: int, words, start_addr: int = 0):
        buf = bytearray([0x80 | ((core_id & 1) << 5) | (start_addr & 0x1F)])
        for w in words:
            w &= 0x3FFFF
            buf.extend([w & 0xFF, (w >> 8) & 0xFF, (w >> 16) & 0x03])
        self.cs.value(0)
        self.spi.write(buf)
        self.cs.value(1)


def run_self_test():
    """Verify dual-core internal hardware loopback (0xA55A) on live silicon."""
    host = ProtocolEmulatorHost()
    tx_words = [0x00601, 0x00480, 0x00780, 0x0062F, 0x01301, 0x00044, 0x01E01]
    rx_words = [0x001C0, 0x0062F, 0x00740, 0x01D42, 0x01201, 0x00044, 0x00420, 0x00000]

    host.write_reg8(host.REG_SYS_CTRL, 0x0C)
    host.load_program(0, tx_words)
    host.load_program(1, rx_words)
    host.write_reg16(host.REG_CORE0_EXEC_CTRL, (6 << 5) | 1)
    host.write_reg16(host.REG_CORE1_PIN_BASE, (10 << 10) | (12 << 5) | 12)
    host.write_reg16(host.REG_CORE1_SHIFT_CTRL, (1 << 13) | (1 << 12) | 16)
    host.write_reg8(host.REG_XBAR_CTRL, 0x09)  # LOOPBACK_01 | BYPASS_PADS
    host.write_reg16(host.REG_CORE0_TX_FIFO, 0xA55A)
    host.write_reg8(host.REG_SYS_CTRL, 0x03)

    time.sleep_us(20)
    got = host.read_reg16(host.REG_CORE1_RX_FIFO)
    print(f"Loopback Self-Test: got=0x{got:04X}, expected=0xA55A -> {'PASS' if got == 0xA55A else 'FAIL'}")
    return got == 0xA55A


def configure_uart_115200(text: str = "JaneStreet\r\n"):
    """Load `uart_tx.pasm` at 115200 baud (DIV=65 + 27/256 @ 60.0 MHz) and transmit text."""
    host = ProtocolEmulatorHost()
    uart_tx_words = [0x00601, 0x00480, 0x03600, 0x00627, 0x03301, 0x00044, 0x03601]
    host.write_reg8(host.REG_SYS_CTRL, 0x04)
    host.load_program(0, uart_tx_words)
    host.write_reg16(host.REG_CORE0_DIV_INT, 65)
    host.write_reg8(host.REG_CORE0_DIV_FRAC, 27)
    host.write_reg16(host.REG_CORE0_EXEC_CTRL, (6 << 5) | 1)
    host.write_reg8(host.REG_SYS_CTRL, 0x01)
    for ch in text:
        while host.read_reg8(host.REG_SYS_STATUS) & 0x04:  # Poll TX full
            pass
        host.write_reg16(host.REG_CORE0_TX_FIFO, ord(ch))
