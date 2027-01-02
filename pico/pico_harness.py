"""
MicroPython Bring-Up & Interactive Test Harness for Tiny Tapeout Demo Board RP2350.

Targets `tt_um_sandeep271958_uplse` (U-PLSE v3.6, `v3.6-silicon-freeze`, 60.0 MHz system clock,
3x 512x32 IHP SRAM). All 64 Host SPI CSRs match `src/pe_host_spi.sv` (0x00..0x3F, Mode 0,
<= 4.0 MHz recommended / 5.0 MHz absolute max, f_clk / 12).

Two transports are provided:
  - `_MachineSpiTransport`: hardware `SPI0` at `4.0 MHz` default for standalone Pico 2 wiring.
  - `_TTBoardSpiTransport`: **software bit-banged** Mode-0 SPI over `tt.ui_in` / `tt.uo_out`
    for the Tiny Tapeout Demo Board `ttboard` SDK (`60.0 MHz` PWM clock + `tt.uio` exposed).

Usage on Tiny Tapeout Commander WebSerial / RP2350 REPL:
  >>> import pico_harness as asic
  >>> host = asic.ProtocolEmulatorHost.from_ttboard()  # Demo Board ttboard SDK
  >>> asic.run_self_test(host)
  >>> asic.configure_uart_115200(host=host)
"""

try:
    from machine import Pin, SPI
    import time
    _HAS_MACHINE = True
except ImportError:  # CPython host testing with an injected SPI transport
    import time
    _HAS_MACHINE = False


def _sleep_us(us: int) -> None:
    if hasattr(time, "sleep_us"):
        time.sleep_us(us)
    else:
        time.sleep(us * 1e-6)


class _MachineSpiTransport:
    """Default standalone Pico 2 hardware SPI0 Mode-0 transport (4.0 MHz default, CS_N CDC guard)."""

    def __init__(self, spi_id=0, cs_pin=17, sck_pin=18, mosi_pin=19, miso_pin=16, rst_pin=20, baud=4_000_000):
        if not _HAS_MACHINE:
            raise RuntimeError("MicroPython 'machine' module unavailable; supply a custom transport for host tests.")
        if baud > 5_000_000:
            raise ValueError("Host SPI Mode 0 max frequency on 60 MHz silicon is 5.0 MHz (f_clk / 12).")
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

    def reset_asic(self):
        self.rst_n.value(0)
        _sleep_us(10)
        self.rst_n.value(1)
        _sleep_us(5)

    def xfer(self, tx_bytes: bytes) -> bytes:
        rx = bytearray(len(tx_bytes))
        self.cs.value(0)
        # >= 4 sys_clks (>= 67 ns @ 60 MHz) CS_N setup before first rising SCLK edge
        _sleep_us(1)
        self.spi.write_readinto(tx_bytes, rx)
        _sleep_us(1)
        self.cs.value(1)
        return bytes(rx)

    def sleep_us(self, us: int):
        _sleep_us(us)


class _TTBoardSpiTransport:
    """Tiny Tapeout Demo Board (`ttboard`) transport using software bit-banged Mode-0 SPI.

    IMPORTANT: Unlike `_MachineSpiTransport` (hardware `SPI0` at `4.0 MHz` default in
    standalone Pico 2 mode), this transport **software bit-bangs Mode-0 SPI** over
    `tt.ui_in[2:0]` (`[0]=CS_N, [1]=SCLK, [2]=MOSI`, preserving `ui_in[7:3]`) and
    `tt.uo_out[0]` (`MISO`), while keeping `tt.uio` accessible for protocol signals.
    """

    def __init__(self, tt=None, clock_hz: int = 60_000_000, enable_shuttle: bool = True,
                 project_name: str = "tt_um_sandeep271958_uplse"):
        if tt is None:
            from ttboard.demoboard import DemoBoard
            tt = DemoBoard.get()
        self.tt = tt
        self.clock_hz = clock_hz
        if enable_shuttle and hasattr(tt, "shuttle"):
            getattr(tt.shuttle, project_name).enable()
        if hasattr(tt, "clock_project_PWM"):
            tt.clock_project_PWM(clock_hz)
        # Keep ui_in[7:3] untouched; drive CS_N=1, SCLK=0, MOSI=0 on ui_in[2:0]
        cur = int(tt.ui_in.value) & 0xF8
        tt.ui_in.value = cur | 0x01

    def reset_asic(self):
        if hasattr(self.tt, "reset_project"):
            self.tt.reset_project(True)
            _sleep_us(10)
            self.tt.reset_project(False)
            _sleep_us(5)
        cur = int(self.tt.ui_in.value) & 0xF8
        self.tt.ui_in.value = cur | 0x01

    def xfer(self, tx_bytes: bytes) -> bytes:
        base = int(self.tt.ui_in.value) & 0xF8
        rx = bytearray(len(tx_bytes))
        self.tt.ui_in.value = base  # CS_N=0, SCLK=0, MOSI=0
        _sleep_us(1)
        for i, b in enumerate(tx_bytes):
            rb = 0
            for bit in range(7, -1, -1):
                mosi = ((b >> bit) & 1) << 2
                self.tt.ui_in.value = base | mosi
                rb = (rb << 1) | (int(self.tt.uo_out.value) & 1)
                self.tt.ui_in.value = base | mosi | 0x02  # SCLK=1
            rx[i] = rb
        self.tt.ui_in.value = base  # SCLK=0, CS_N=0
        _sleep_us(1)
        self.tt.ui_in.value = base | 0x01  # CS_N=1
        return bytes(rx)

    def sleep_us(self, us: int):
        _sleep_us(us)


class ProtocolEmulatorHost:
    """RP2350 Host Controller for tt_um_sandeep271958_uplse (unified 0x00..0x3F CSR map)."""

    # Global, Crossbar, Wire Memory, Trace & Debug (0x00..0x0F)
    REG_SYS_CTRL = 0x00
    REG_SYS_STATUS = 0x01
    REG_IRQ_FLAGS = 0x02
    REG_XBAR_CTRL = 0x03
    REG_XBAR_OD_MASK = 0x04
    REG_WIRE_MEM_CFG = 0x05
    REG_TRACE_CTRL = 0x06
    REG_TRACE_STATUS = 0x07
    REG_TRACE_TRIG_MASK = 0x08
    REG_TRACE_TRIG_VAL = 0x09
    REG_TRACE_RD_ADDR = 0x0A
    REG_TRACE_DATA = 0x0B
    REG_TRACE_RD_DATA = REG_TRACE_DATA  # legacy alias
    REG_C0_DBG_STATUS = 0x0C
    REG_C1_DBG_STATUS = 0x0D
    REG_CORE0_MEM_ADDR = 0x0E
    REG_CORE1_MEM_ADDR = 0x0F

    # Core 0 Bank (0x10..0x22)
    REG_C0_DIV_INT = 0x10
    REG_C0_DIV_FRAC = 0x11
    REG_C0_WRAP_TARGET = 0x12
    REG_C0_WRAP_END = 0x13
    REG_C0_SHIFT_CTRL = 0x14
    REG_C0_PIN_BASE = 0x15
    REG_C0_PIN_SIDE = 0x16
    REG_C0_PIN_WIDTH = 0x17
    REG_C0_PLSE_CFG = 0x18
    REG_C0_CRC_POLY = 0x19
    REG_C0_CRC_INIT = 0x1A
    REG_C0_CRC_CTRL = 0x1B
    REG_C0_CRC_VAL = 0x1C
    REG_C0_PLSE_FILT = 0x1D
    REG_C0_PAT_MATCH = 0x1E
    REG_C0_FSM_PORT = 0x1F
    REG_C0_FAULT_CFG = 0x20
    REG_C0_TX_FIFO = 0x21
    REG_C0_RX_FIFO = 0x22

    # Core 1 Bank (0x28..0x3A)
    REG_C1_DIV_INT = 0x28
    REG_C1_DIV_FRAC = 0x29
    REG_C1_WRAP_TARGET = 0x2A
    REG_C1_WRAP_END = 0x2B
    REG_C1_SHIFT_CTRL = 0x2C
    REG_C1_PIN_BASE = 0x2D
    REG_C1_PIN_SIDE = 0x2E
    REG_C1_PIN_WIDTH = 0x2F
    REG_C1_PLSE_CFG = 0x30
    REG_C1_CRC_POLY = 0x31
    REG_C1_CRC_INIT = 0x32
    REG_C1_CRC_CTRL = 0x33
    REG_C1_CRC_VAL = 0x34
    REG_C1_PLSE_FILT = 0x35
    REG_C1_PAT_MATCH = 0x36
    REG_C1_FSM_PORT = 0x37
    REG_C1_FAULT_CFG = 0x38
    REG_C1_TX_FIFO = 0x39
    REG_C1_RX_FIFO = 0x3A

    # v3.6 Wire Memory Burst, Temporal Assertion, PRNG & Bit Period (0x23..0x27, 0x3B..0x3F)
    REG_STREAM_LEN = 0x23
    REG_ASSERT_CTRL = 0x24
    REG_ASSERT_STATUS = 0x25
    REG_ASSERT_SEL_CFG = 0x26
    REG_ASSERT_THRESH = 0x27
    REG_ASSERT_LOG = 0x3B
    REG_ASSERT_IDX = 0x3C
    REG_PRNG_SEED = 0x3D
    REG_C0_PLSE_BIT_CLKS = 0x3E
    REG_C1_PLSE_BIT_CLKS = 0x3F

    ASSERT_CTRL_MASK = 0x3333

    def __init__(self, spi_id=0, cs_pin=17, sck_pin=18, mosi_pin=19, miso_pin=16, rst_pin=20, baud=4_000_000, transport=None):
        self.transport = transport if transport is not None else _MachineSpiTransport(
            spi_id=spi_id,
            cs_pin=cs_pin,
            sck_pin=sck_pin,
            mosi_pin=mosi_pin,
            miso_pin=miso_pin,
            rst_pin=rst_pin,
            baud=baud,
        )
        self.reset_asic()

    @classmethod
    def from_ttboard(cls, tt=None, clock_hz: int = 60_000_000, enable_shuttle: bool = True,
                     project_name: str = "tt_um_sandeep271958_uplse"):
        """Construct a host targeting the Tiny Tapeout Demo Board `ttboard` SDK.

        Note: `_TTBoardSpiTransport` **software bit-bangs Mode-0 SPI** over
        `tt.ui_in[2:0]` (`CS_N`/`SCLK`/`MOSI`) and `tt.uo_out[0]` (`MISO`) while
        setting `tt.clock_project_PWM(clock_hz)` and leaving `tt.uio` accessible —
        distinct from hardware `SPI0` at `4.0 MHz` in standalone Pico 2 mode.
        """
        transport = _TTBoardSpiTransport(
            tt=tt,
            clock_hz=clock_hz,
            enable_shuttle=enable_shuttle,
            project_name=project_name,
        )
        return cls(transport=transport)

    def reset_asic(self):
        self.transport.reset_asic()

    def write_reg8(self, addr: int, val: int):
        self.transport.xfer(bytes([0x40 | (addr & 0x3F), val & 0xFF]))

    def write_reg16(self, addr: int, val: int):
        self.transport.xfer(bytes([0x40 | (addr & 0x3F), val & 0xFF, (val >> 8) & 0xFF]))

    def write_reg32(self, addr: int, val: int):
        self.transport.xfer(bytes([
            0x40 | (addr & 0x3F),
            val & 0xFF,
            (val >> 8) & 0xFF,
            (val >> 16) & 0xFF,
            (val >> 24) & 0xFF,
        ]))

    def read_reg8(self, addr: int) -> int:
        return self.transport.xfer(bytes([addr & 0x3F, 0x00]))[1]

    def read_reg16(self, addr: int) -> int:
        rx = self.transport.xfer(bytes([addr & 0x3F, 0x00, 0x00]))
        return rx[1] | (rx[2] << 8)

    def read_reg32(self, addr: int) -> int:
        rx = self.transport.xfer(bytes([addr & 0x3F, 0x00, 0x00, 0x00, 0x00]))
        return rx[1] | (rx[2] << 8) | (rx[3] << 16) | (rx[4] << 24)

    def load_program(self, core_id: int, words, start_addr: int = 0):
        """Load 32-bit ISA v3.1 instructions (with [31] odd parity) into 512x32 SRAM via CMD 10."""
        mem_reg = self.REG_CORE0_MEM_ADDR if (core_id & 1) == 0 else self.REG_CORE1_MEM_ADDR
        self.write_reg16(mem_reg, start_addr & 0x1FF)
        buf = bytearray([0x80 | (0x20 if (core_id & 1) else 0x00)])
        for w in words:
            w &= 0xFFFFFFFF
            buf.extend([w & 0xFF, (w >> 8) & 0xFF, (w >> 16) & 0xFF, (w >> 24) & 0xFF])
        self.transport.xfer(bytes(buf))

    def load_fsm_lut(self, core_id: int, tx_entries=None, rx_entries=None):
        """Program U-PLSE 4-state TX (addr 0..7, 6-bit) and RX (addr 8..23, 5-bit) FSM LUT entries."""
        is_c1 = bool(core_id & 1)
        mem_reg = self.REG_CORE1_MEM_ADDR if is_c1 else self.REG_CORE0_MEM_ADDR
        port_reg = self.REG_C1_FSM_PORT if is_c1 else self.REG_C0_FSM_PORT
        if tx_entries:
            self.write_reg16(mem_reg, 0)
            for entry in tx_entries:
                self.write_reg16(port_reg, entry & 0x3F)
        if rx_entries:
            self.write_reg16(mem_reg, 8)
            for entry in rx_entries:
                self.write_reg16(port_reg, entry & 0x1F)

    def read_trace_words(self, count: int, start_addr: int = 0) -> list:
        """Stream `count` 32-bit RLE records ({pins[15:0], run_len[15:0]}) from u_sram_trace via CMD 11."""
        if count <= 0:
            return []
        self.write_reg16(self.REG_TRACE_RD_ADDR, start_addr & 0x1FF)
        rx = self.transport.xfer(bytes([0xC2] + [0x00] * (4 * count)))
        out = []
        for idx in range(count):
            base = 1 + 4 * idx
            out.append(rx[base] | (rx[base + 1] << 8) | (rx[base + 2] << 16) | (rx[base + 3] << 24))
        return out


def run_self_test(host=None) -> bool:
    """Verify dual-core v3.1 internal hardware loopback (0xA55A @ DIV_INT=3) and SRAM parity."""
    if host is None:
        host = ProtocolEmulatorHost()

    # Core 0: loopback_dual TX (`SET PINS,1; PULL BLOCK; IRQ WAIT 0; SET X,15; OUT PINS,1 [2]; JMP X--; SET PINS,1 [3]`)
    tx_words = [0x00006001, 0x00004A00, 0x80007800, 0x0000620F, 0x80023001, 0x80000404, 0x00036001]
    # Core 1: loopback_dual RX (`WAIT 1 IRQ 0; IRQ CLEAR 0; SET X,15; NOP [1]; IN PINS,1 [2]; JMP X--; PUSH BLOCK`)
    rx_words = [0x00001A00, 0x80007400, 0x0000620F, 0x00015402, 0x00022001, 0x80000404, 0x80004200]

    host.write_reg8(host.REG_SYS_CTRL, 0x0C)  # sw_rst_c0 | sw_rst_c1, cores halted
    host.load_program(0, tx_words)
    host.load_program(1, rx_words)

    host.write_reg16(host.REG_C0_DIV_INT, 3)  # Zero-bubble divider (DIV_INT >= 3)
    host.write_reg16(host.REG_C1_DIV_INT, 3)
    host.write_reg16(host.REG_C0_WRAP_TARGET, 1)
    host.write_reg16(host.REG_C0_WRAP_END, 6)
    host.write_reg16(host.REG_C0_PIN_BASE, (10 << 10) | (10 << 5) | 10)
    host.write_reg8(host.REG_C0_PIN_WIDTH, 0x11)
    host.write_reg16(host.REG_C0_SHIFT_CTRL, (1 << 12) | (16 << 5) | 16)  # out_dir=1 LSB-first

    host.write_reg16(host.REG_C1_WRAP_TARGET, 0)
    host.write_reg16(host.REG_C1_WRAP_END, 6)
    host.write_reg16(host.REG_C1_PIN_BASE, (10 << 10) | (10 << 5) | 10)
    host.write_reg16(host.REG_C1_SHIFT_CTRL, (1 << 13) | (1 << 12) | (16 << 5) | 16)  # in_dir=1 LSB-first

    host.write_reg8(host.REG_XBAR_CTRL, 0x09)  # LOOPBACK_01 | BYPASS_PADS
    host.write_reg16(host.REG_C0_TX_FIFO, 0xA55A)
    host.write_reg8(host.REG_SYS_CTRL, 0x03)  # Enable Core 0 & Core 1

    host.transport.sleep_us(50)
    got = host.read_reg16(host.REG_C1_RX_FIFO)
    dbg0 = host.read_reg16(host.REG_C0_DBG_STATUS)
    dbg1 = host.read_reg16(host.REG_C1_DBG_STATUS)
    parity_ok = ((dbg0 >> 12) & 1) == 0 and ((dbg1 >> 12) & 1) == 0
    ok = (got == 0xA55A) and parity_ok
    print(f"Loopback Self-Test: got=0x{got:04X}, expected=0xA55A, parity_ok={parity_ok} -> {'PASS' if ok else 'FAIL'}")
    return ok


def configure_uart_115200(text: str = "JaneStreet\r\n", host=None):
    """Load v3.1 `uart_tx.pasm` at 115200 baud (DIV=65 + 27/256 @ 60.0 MHz) and transmit text."""
    if host is None:
        host = ProtocolEmulatorHost()

    uart_tx_words = [0x00006001, 0x00004A00, 0x80066000, 0x80006207, 0x00063001, 0x80000404, 0x00066001]
    host.write_reg8(host.REG_SYS_CTRL, 0x04)  # Reset & halt Core 0
    host.load_program(0, uart_tx_words)
    host.write_reg16(host.REG_C0_DIV_INT, 65)
    host.write_reg8(host.REG_C0_DIV_FRAC, 27)
    host.write_reg16(host.REG_C0_WRAP_TARGET, 1)
    host.write_reg16(host.REG_C0_WRAP_END, 6)
    host.write_reg16(host.REG_C0_PIN_BASE, (0 << 10) | (10 << 5) | 10)  # uo_out[2] (pin 10)
    host.write_reg8(host.REG_C0_PIN_WIDTH, 0x11)
    host.write_reg16(host.REG_C0_SHIFT_CTRL, (1 << 12) | (8 << 5) | 8)  # out_dir=1 LSB-first, 8-bit frame
    host.write_reg8(host.REG_XBAR_CTRL, 0x00)
    host.write_reg8(host.REG_SYS_CTRL, 0x01)  # Enable Core 0

    for ch in text:
        while host.read_reg16(host.REG_SYS_STATUS) & (1 << 5):  # Poll C0_TX_FULL (bit 5)
            pass
        host.write_reg16(host.REG_C0_TX_FIFO, ord(ch) & 0xFF)
