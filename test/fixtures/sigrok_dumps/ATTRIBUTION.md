# Real-Hardware `sigrok-dumps` Test Fixtures — Attribution & Provenance

All `.sr` files in this directory are **unmodified, genuine real-hardware logic analyzer captures** sourced directly from the public-domain [`sigrokproject/sigrok-dumps`](https://github.com/sigrokproject/sigrok-dumps) repository at commit **`0ad13477abc959d37fc9a5acbd23901c371c9c76`**.

## License
Per the upstream `sigrokproject/sigrok-dumps` README, all captures are released into the **public domain** by their respective authors.

## Fixture Inventory

| Local File | Upstream Path (`0ad13477...`) | Bytes | SHA-256 | Hardware Setup & Sample Rate | Replay Rate in `test_sigrok_dumps.py` |
| :--- | :--- | :---: | :--- | :--- | :--- |
| **`spi_mx25l1605d_0x9f.sr`** | `spi/spiflash/macronix_mx25l1605d/cmd/0x9f.sr` | `486` | `51326b791ea4de6a869aa8fdf9c889021fe7bbc3dc9744b2b0eff81a440abcbe` | **Macronix MX25L1605D** SPI NOR flash (`RDID 0x9F` -> JEDEC ID `0xC2 0x20 0x15`), probed at **`25 MHz`** (`probe1=CS#, probe2=MISO, probe3=CLK, probe4=MOSI`). | **`1/10×` wall-clock (`2.5 MHz` sample replay = `24` `60 MHz` clks/sample)** so U-PLSE's 2-FF sync + 2-stage `PLSE_FILT` deglitcher + dual-core passive sniffer captures all 32 edges cleanly (`~1 MHz` effective SCLK). |
| **`i2c_ds1307_200khz.sr`** | `i2c/rtc_dallas_ds1307/rtc_ds1307_200khz.sr` | `620` | `963b2d1d34a7a1dedbbe04c59b70de305d4c19f8ae9789a8029ce2495795b96d` | **Dallas DS1307** I2C RTC driven by Linux `hwclock`, captured with Open Bench Logic Sniffer at **`200 kHz`** (`probe1=SCL, probe2=SDA`, `trigger2=0`, sigrok 0.2.0 `logic-1` archive). | **`1:1` real-time (`300` `60 MHz` clks/sample)** across the first two complete transactions (`Write` 9 B + `Sr` `Read` 2 B + 8 B = **19 bytes + ACKs/NACK**), passing through 2-FF sync + 2-stage `PLSE_FILT` deglitcher. |
| **`uart_stm32_115200.sr`** | `uart/hello_world/8n1/hello_world_8n1_115200.sr` | `567` | `e72b96efdb30ef33e1a7a2a4e1bd814cd47d5474b67a1d5adb68d4c5ad47ab24` | **Olimex STM32-H103** (ARM Cortex-M3) `USART1.TX` transmitting `"Hello World!\r\n"` at `115,200` baud 8N1, captured with ChronoVu LA8 at **`1 MHz`** (`probe1=TX`). | **`1:1` real-time (`60` `60 MHz` clks/sample)** across all `3,650` samples (`42` bytes), passing through 2-FF sync + 2-stage `PLSE_FILT` deglitcher + **Hardware Signed-Trim Edge-Resync RX CDR (`cdr_en=1`)**. |

## Verification Commands
Each fixture is decoded live by unmodified `sigrok-cli` inside `test/test_sigrok_dumps.py` to establish ground truth (never hardcoded):
```bash
sigrok-cli -i test/fixtures/sigrok_dumps/spi_mx25l1605d_0x9f.sr -P spi:cs=CS#:miso=MISO:clk=CLK:mosi=MOSI
sigrok-cli -i test/fixtures/sigrok_dumps/i2c_ds1307_200khz.sr -P i2c:scl=SCL:sda=SDA
sigrok-cli -i test/fixtures/sigrok_dumps/uart_stm32_115200.sr -P uart:rx=TX:baudrate=115200:format=hex
```
