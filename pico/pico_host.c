/**
 * Tiny Tapeout Demo Board RP2350 C SDK Host Driver (`tt_um_sandeep271958_uplse`)
 *
 * Targets U-PLSE v3.6 (`v3.6-silicon-freeze`, dual-core 60.0 MHz ASIC, 3x 512x32 IHP SRAM).
 * Unified 0x00..0x3F register map (all 64 CSRs) matching `src/pe_host_spi.sv`:
 *   - SPI Mode 0 (CPOL=0, CPHA=0), <= 4.0 MHz recommended (5.0 MHz max, f_clk / 12 @ 60 MHz)
 *   - >= 67 ns (4 sys_clk) CS_N setup guard across 2-FF CDC synchronizer
 *   - CMD 10 32-bit LE burst loader with [31] odd-parity bits into 512x32 SRAM
 *
 * Board Compatibility:
 *   - Default pins below target a standalone Pico 2 (RP2350) wired to hardware SPI0.
 *   - For the Tiny Tapeout Demo Board (`ttboard` MicroPython SDK, 60.0 MHz PWM clock
 *     + `tt.ui_in`/`tt.uo_out`/`tt.uio`), use `ProtocolEmulatorHost.from_ttboard()` in
 *     `pico/pico_harness.py`, or override `SPI_PORT`/`PIN_*`/`HOST_SPI_BAUD_HZ` via
 *     compiler `-D` flags (define `TT_DEMOBOARD` to document a board-specific override).
 */

#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include "pico/stdlib.h"
#include "hardware/spi.h"
#include "hardware/gpio.h"

#ifndef HOST_SPI_BAUD_HZ
#define HOST_SPI_BAUD_HZ 4000000u /* <= 4.0 MHz recommended (5.0 MHz absolute max) */
#endif

#if HOST_SPI_BAUD_HZ > 5000000u
#error "Host SPI Mode 0 absolute max on 60 MHz silicon is 5.0 MHz (f_clk / 12)."
#endif

/* Standalone Pico 2 hardware SPI0 defaults (override via -D flags for other wiring). */
#ifdef TT_DEMOBOARD
/* Tiny Tapeout Demo Board note: pin routing varies by carrier PCB revision.
 * Supply matching -DSPI_PORT/-DPIN_* overrides for C SDK builds, or use
 * ProtocolEmulatorHost.from_ttboard() (tt.ui_in/uo_out/uio, 60 MHz PWM) in MicroPython. */
#endif

#ifndef SPI_PORT
#define SPI_PORT    spi0
#endif
#ifndef PIN_MISO
#define PIN_MISO    16
#endif
#ifndef PIN_CS_N
#define PIN_CS_N    17
#endif
#ifndef PIN_SCK
#define PIN_SCK     18
#endif
#ifndef PIN_MOSI
#define PIN_MOSI    19
#endif
#ifndef PIN_RST_N
#define PIN_RST_N   20
#endif
#ifndef PIN_IRQ
#define PIN_IRQ     21
#endif

/* Global, Crossbar, Wire Memory, Trace & Debug (0x00..0x0F) */
#define REG_SYS_CTRL        0x00u
#define REG_SYS_STATUS      0x01u
#define REG_IRQ_FLAGS       0x02u
#define REG_XBAR_CTRL       0x03u
#define REG_XBAR_OD_MASK    0x04u
#define REG_WIRE_MEM_CFG    0x05u
#define REG_TRACE_CTRL      0x06u
#define REG_TRACE_STATUS    0x07u
#define REG_TRACE_TRIG_MASK 0x08u
#define REG_TRACE_TRIG_VAL  0x09u
#define REG_TRACE_RD_ADDR   0x0Au
#define REG_TRACE_DATA      0x0Bu
#define REG_TRACE_RD_DATA   REG_TRACE_DATA /* legacy alias */
#define REG_C0_DBG_STATUS   0x0Cu
#define REG_C1_DBG_STATUS   0x0Du
#define REG_CORE0_MEM_ADDR  0x0Eu
#define REG_CORE1_MEM_ADDR  0x0Fu

/* Core 0 Bank (0x10..0x22) */
#define REG_C0_DIV_INT      0x10u
#define REG_C0_DIV_FRAC     0x11u
#define REG_C0_WRAP_TARGET  0x12u
#define REG_C0_WRAP_END     0x13u
#define REG_C0_SHIFT_CTRL   0x14u
#define REG_C0_PIN_BASE     0x15u
#define REG_C0_PIN_SIDE     0x16u
#define REG_C0_PIN_WIDTH    0x17u
#define REG_C0_PLSE_CFG     0x18u
#define REG_C0_CRC_POLY     0x19u
#define REG_C0_CRC_INIT     0x1Au
#define REG_C0_CRC_CTRL     0x1Bu
#define REG_C0_CRC_VAL      0x1Cu
#define REG_C0_PLSE_FILT    0x1Du
#define REG_C0_PAT_MATCH    0x1Eu
#define REG_C0_FSM_PORT     0x1Fu
#define REG_C0_FAULT_CFG    0x20u
#define REG_C0_TX_FIFO      0x21u
#define REG_C0_RX_FIFO      0x22u

/* Core 1 Bank (0x28..0x3A) */
#define REG_C1_DIV_INT      0x28u
#define REG_C1_DIV_FRAC     0x29u
#define REG_C1_WRAP_TARGET  0x2Au
#define REG_C1_WRAP_END     0x2Bu
#define REG_C1_SHIFT_CTRL   0x2Cu
#define REG_C1_PIN_BASE     0x2Du
#define REG_C1_PIN_SIDE     0x2Eu
#define REG_C1_PIN_WIDTH    0x2Fu
#define REG_C1_PLSE_CFG     0x30u
#define REG_C1_CRC_POLY     0x31u
#define REG_C1_CRC_INIT     0x32u
#define REG_C1_CRC_CTRL     0x33u
#define REG_C1_CRC_VAL      0x34u
#define REG_C1_PLSE_FILT    0x35u
#define REG_C1_PAT_MATCH    0x36u
#define REG_C1_FSM_PORT     0x37u
#define REG_C1_FAULT_CFG    0x38u
#define REG_C1_TX_FIFO      0x39u
#define REG_C1_RX_FIFO      0x3Au

/* v3.6 Wire Memory Burst, Temporal Assertion, PRNG & Bit Period (0x23..0x27, 0x3B..0x3F) */
#define REG_STREAM_LEN       0x23u
#define REG_ASSERT_CTRL      0x24u
#define REG_ASSERT_STATUS    0x25u
#define REG_ASSERT_SEL_CFG   0x26u
#define REG_ASSERT_THRESH    0x27u
#define REG_ASSERT_LOG       0x3Bu
#define REG_ASSERT_IDX       0x3Cu
#define REG_PRNG_SEED        0x3Du
#define REG_C0_PLSE_BIT_CLKS 0x3Eu
#define REG_C1_PLSE_BIT_CLKS 0x3Fu

#define ASSERT_CTRL_MASK      0x3333u
#define SYS_STATUS_C0_TX_FULL (1u << 5)
#define SYS_STATUS_ANY_CORE_ERR (1u << 15)

static inline void cs_select(void) {
    gpio_put(PIN_CS_N, 0);
    /* Wait >= 4 system clocks (>= 67 ns @ 60 MHz) for 2-FF CS_N CDC setup */
    busy_wait_us_32(1);
}

static inline void cs_deselect(void) {
    busy_wait_us_32(1);
    gpio_put(PIN_CS_N, 1);
}

void asic_write_reg8(uint8_t addr, uint8_t val) {
    uint8_t pkt[2] = {(uint8_t)(0x40u | (addr & 0x3Fu)), val};
    cs_select();
    spi_write_blocking(SPI_PORT, pkt, 2);
    cs_deselect();
}

void asic_write_reg16(uint8_t addr, uint16_t val) {
    uint8_t pkt[3] = {
        (uint8_t)(0x40u | (addr & 0x3Fu)),
        (uint8_t)(val & 0xFFu),
        (uint8_t)((val >> 8) & 0xFFu),
    };
    cs_select();
    spi_write_blocking(SPI_PORT, pkt, 3);
    cs_deselect();
}

void asic_write_reg32(uint8_t addr, uint32_t val) {
    uint8_t pkt[5] = {
        (uint8_t)(0x40u | (addr & 0x3Fu)),
        (uint8_t)(val & 0xFFu),
        (uint8_t)((val >> 8) & 0xFFu),
        (uint8_t)((val >> 16) & 0xFFu),
        (uint8_t)((val >> 24) & 0xFFu),
    };
    cs_select();
    spi_write_blocking(SPI_PORT, pkt, 5);
    cs_deselect();
}

uint8_t asic_read_reg8(uint8_t addr) {
    uint8_t tx[2] = {(uint8_t)(addr & 0x3Fu), 0x00u};
    uint8_t rx[2] = {0};
    cs_select();
    spi_write_read_blocking(SPI_PORT, tx, rx, 2);
    cs_deselect();
    return rx[1];
}

uint16_t asic_read_reg16(uint8_t addr) {
    uint8_t tx[3] = {(uint8_t)(addr & 0x3Fu), 0x00u, 0x00u};
    uint8_t rx[3] = {0};
    cs_select();
    spi_write_read_blocking(SPI_PORT, tx, rx, 3);
    cs_deselect();
    return (uint16_t)rx[1] | ((uint16_t)rx[2] << 8);
}

uint32_t asic_read_reg32(uint8_t addr) {
    uint8_t tx[5] = {(uint8_t)(addr & 0x3Fu), 0, 0, 0, 0};
    uint8_t rx[5] = {0};
    cs_select();
    spi_write_read_blocking(SPI_PORT, tx, rx, 5);
    cs_deselect();
    return (uint32_t)rx[1] | ((uint32_t)rx[2] << 8) | ((uint32_t)rx[3] << 16) | ((uint32_t)rx[4] << 24);
}

void asic_load_program(uint8_t core_id, const uint32_t *words, size_t count, uint16_t start_addr) {
    uint8_t mem_reg = (core_id & 1u) ? REG_CORE1_MEM_ADDR : REG_CORE0_MEM_ADDR;
    uint8_t hdr = (uint8_t)(0x80u | ((core_id & 1u) ? 0x20u : 0x00u));
    asic_write_reg16(mem_reg, start_addr & 0x01FFu);
    cs_select();
    spi_write_blocking(SPI_PORT, &hdr, 1);
    for (size_t i = 0; i < count; i++) {
        uint32_t w = words[i];
        uint8_t bytes[4] = {
            (uint8_t)(w & 0xFFu),
            (uint8_t)((w >> 8) & 0xFFu),
            (uint8_t)((w >> 16) & 0xFFu),
            (uint8_t)((w >> 24) & 0xFFu),
        };
        spi_write_blocking(SPI_PORT, bytes, 4);
    }
    cs_deselect();
}

void asic_load_fsm_lut(uint8_t core_id, const uint8_t *tx_entries, size_t n_tx,
                       const uint8_t *rx_entries, size_t n_rx) {
    uint8_t mem_reg  = (core_id & 1u) ? REG_CORE1_MEM_ADDR : REG_CORE0_MEM_ADDR;
    uint8_t port_reg = (core_id & 1u) ? REG_C1_FSM_PORT    : REG_C0_FSM_PORT;
    if (tx_entries && n_tx > 0) {
        asic_write_reg16(mem_reg, 0);
        for (size_t i = 0; i < n_tx; i++) {
            asic_write_reg16(port_reg, tx_entries[i] & 0x3Fu);
        }
    }
    if (rx_entries && n_rx > 0) {
        asic_write_reg16(mem_reg, 8);
        for (size_t i = 0; i < n_rx; i++) {
            asic_write_reg16(port_reg, rx_entries[i] & 0x1Fu);
        }
    }
}

void asic_read_trace_stream(uint32_t *out_words, size_t count, uint16_t start_addr) {
    uint8_t cmd = 0xC2u;
    uint8_t zeros[4] = {0, 0, 0, 0};
    asic_write_reg16(REG_TRACE_RD_ADDR, start_addr & 0x01FFu);
    cs_select();
    spi_write_blocking(SPI_PORT, &cmd, 1);
    for (size_t i = 0; i < count; i++) {
        uint8_t rx[4] = {0};
        spi_write_read_blocking(SPI_PORT, zeros, rx, 4);
        out_words[i] = (uint32_t)rx[0] | ((uint32_t)rx[1] << 8) |
                       ((uint32_t)rx[2] << 16) | ((uint32_t)rx[3] << 24);
    }
    cs_deselect();
}

bool asic_run_self_test(void) {
    /* Verified v3.1 loopback_dual @ DIV_INT=3 (0 branch bubbles, [31] odd parity) */
    static const uint32_t tx_words[7] = {
        0x00006001u, 0x00004A00u, 0x80007800u, 0x0000620Fu,
        0x80023001u, 0x80000404u, 0x00036001u,
    };
    static const uint32_t rx_words[7] = {
        0x00001A00u, 0x80007400u, 0x0000620Fu, 0x00015402u,
        0x00022001u, 0x80000404u, 0x80004200u,
    };

    asic_write_reg8(REG_SYS_CTRL, 0x0Cu);
    asic_load_program(0, tx_words, 7, 0);
    asic_load_program(1, rx_words, 7, 0);

    asic_write_reg16(REG_C0_DIV_INT, 3);
    asic_write_reg16(REG_C1_DIV_INT, 3);
    asic_write_reg16(REG_C0_WRAP_TARGET, 1);
    asic_write_reg16(REG_C0_WRAP_END, 6);
    asic_write_reg16(REG_C0_PIN_BASE, (10u << 10) | (10u << 5) | 10u);
    asic_write_reg8(REG_C0_PIN_WIDTH, 0x11u);
    asic_write_reg16(REG_C0_SHIFT_CTRL, (1u << 12) | (16u << 5) | 16u);

    asic_write_reg16(REG_C1_WRAP_TARGET, 0);
    asic_write_reg16(REG_C1_WRAP_END, 6);
    asic_write_reg16(REG_C1_PIN_BASE, (10u << 10) | (10u << 5) | 10u);
    asic_write_reg16(REG_C1_SHIFT_CTRL, (1u << 13) | (1u << 12) | (16u << 5) | 16u);

    asic_write_reg8(REG_XBAR_CTRL, 0x09u); /* LOOPBACK_01 | BYPASS_PADS */
    asic_write_reg16(REG_C0_TX_FIFO, 0xA55Au);
    asic_write_reg8(REG_SYS_CTRL, 0x03u);

    sleep_us(50);
    uint16_t rx_val = asic_read_reg16(REG_C1_RX_FIFO);
    uint16_t dbg0 = asic_read_reg16(REG_C0_DBG_STATUS);
    uint16_t dbg1 = asic_read_reg16(REG_C1_DBG_STATUS);
    bool parity_ok = (((dbg0 >> 12) & 1u) == 0u) && (((dbg1 >> 12) & 1u) == 0u);
    bool ok = (rx_val == 0xA55Au) && parity_ok;
    printf("[ASIC] Internal 0xA55A Loopback Self-Test: rx=0x%04X parity=%d -> %s\n",
           rx_val, parity_ok ? 1 : 0, ok ? "PASS" : "FAIL");
    return ok;
}

int main(void) {
    stdio_init_all();

    /* SPI Mode 0 at 4.0 MHz recommended (5.0 MHz max = f_clk / 12 @ 60.0 MHz) */
    spi_init(SPI_PORT, HOST_SPI_BAUD_HZ);
    spi_set_format(SPI_PORT, 8, SPI_CPOL_0, SPI_CPHA_0, SPI_MSB_FIRST);
    gpio_set_function(PIN_MISO, GPIO_FUNC_SPI);
    gpio_set_function(PIN_SCK, GPIO_FUNC_SPI);
    gpio_set_function(PIN_MOSI, GPIO_FUNC_SPI);

    gpio_init(PIN_CS_N);
    gpio_set_dir(PIN_CS_N, GPIO_OUT);
    gpio_put(PIN_CS_N, 1);

    gpio_init(PIN_RST_N);
    gpio_set_dir(PIN_RST_N, GPIO_OUT);
    gpio_put(PIN_RST_N, 0);
    sleep_ms(1);
    gpio_put(PIN_RST_N, 1);
    sleep_us(50);

    if (!asic_run_self_test()) {
        printf("[ASIC] Self-test FAILED; inspect C0/C1_DBG_STATUS.\n");
    }

    /* Configure Core 0 for 115200 baud UART TX (DIV=65 + 27/256 @ 60.0 MHz) */
    static const uint32_t uart_tx_words[7] = {
        0x00006001u, 0x00004A00u, 0x80066000u, 0x80006207u,
        0x00063001u, 0x80000404u, 0x00066001u,
    };
    asic_write_reg8(REG_SYS_CTRL, 0x04u);
    asic_load_program(0, uart_tx_words, 7, 0);
    asic_write_reg16(REG_C0_DIV_INT, 65);
    asic_write_reg8(REG_C0_DIV_FRAC, 27);
    asic_write_reg16(REG_C0_WRAP_TARGET, 1);
    asic_write_reg16(REG_C0_WRAP_END, 6);
    asic_write_reg16(REG_C0_PIN_BASE, (0u << 10) | (10u << 5) | 10u);
    asic_write_reg8(REG_C0_PIN_WIDTH, 0x11u);
    asic_write_reg16(REG_C0_SHIFT_CTRL, (1u << 12) | (8u << 5) | 8u);
    asic_write_reg8(REG_XBAR_CTRL, 0x00u);
    asic_write_reg8(REG_SYS_CTRL, 0x01u);

    const char *msg = "JaneStreet U-PLSE 60MHz\r\n";
    for (const char *p = msg; *p; ++p) {
        while (asic_read_reg16(REG_SYS_STATUS) & SYS_STATUS_C0_TX_FULL) {
            tight_loop_contents();
        }
        asic_write_reg16(REG_C0_TX_FIFO, (uint16_t)(uint8_t)(*p));
    }

    while (true) {
        uint16_t st = asic_read_reg16(REG_SYS_STATUS);
        uint16_t dbg0 = asic_read_reg16(REG_C0_DBG_STATUS);
        printf("[ASIC] SYS_STATUS=0x%04X C0_DBG=0x%04X\n", st, dbg0);
        sleep_ms(1000);
    }
    return 0;
}
