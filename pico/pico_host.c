/**
 * @file pico_host.c
 * @brief Ultra-low-latency Raspberry Pi Pico / RP2350 Host SPI Driver
 *        for the Dual-Core U-PLSE Protocol Emulator ASIC (Tiny Tapeout ihp-sg13cmos5l).
 *
 * Compatible with both the onboard RP2350 (60.0 MHz system clock) on the official
 * Tiny Tapeout Demo Board and standalone RP2350/RP2040 HIL wiring via Pico SDK.
 */

#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
#include "pico/stdlib.h"
#include "hardware/spi.h"
#include "hardware/gpio.h"

/* Default RP2350/RP2040 SPI0 <-> Tiny Tapeout Harness Pinout */
#define ASIC_SPI_INST       spi0
#define ASIC_PIN_CS_N       17  /* -> ui_in[0] (HOST_CS_N) */
#define ASIC_PIN_SCLK       18  /* -> ui_in[1] (HOST_SCLK) */
#define ASIC_PIN_MOSI       19  /* -> ui_in[2] (HOST_MOSI) */
#define ASIC_PIN_MISO       16  /* <- uo_out[0] (HOST_MISO) */
#define ASIC_PIN_RST_N      20  /* -> rst_n */
#define ASIC_SPI_BAUD_HZ    (5 * 1000 * 1000) /* 5.0 MHz (<= f_clk/12 @ 60 MHz for 2-FF CDC) */

/* Host SPI Command Opcodes (CMD[7:6]) */
#define SPI_CMD_READ_REG    0x00u
#define SPI_CMD_WRITE_REG   0x40u
#define SPI_CMD_WRITE_IMEM  0x80u
#define SPI_CMD_STREAM_FIFO 0xC0u

/* Memory-Mapped ASIC Register Map (0x00 .. 0x22) */
typedef enum {
    REG_SYS_CTRL        = 0x00,
    REG_SYS_STATUS      = 0x01,
    REG_CORE0_DIV_INT   = 0x02,
    REG_CORE0_DIV_FRAC  = 0x03,
    REG_CORE1_DIV_INT   = 0x04,
    REG_CORE1_DIV_FRAC  = 0x05,
    REG_CORE0_PLSE_LINE = 0x06,
    REG_CORE0_PLSE_POLY = 0x07,
    REG_CORE0_PLSE_INIT = 0x08,
    REG_CORE0_PLSE_CTRL = 0x09,
    REG_CORE0_PLSE_FILT = 0x0A,
    REG_CORE1_PLSE_LINE = 0x0B,
    REG_CORE1_PLSE_POLY = 0x0C,
    REG_CORE1_PLSE_INIT = 0x0D,
    REG_CORE1_PLSE_CTRL = 0x0E,
    REG_CORE1_PLSE_FILT = 0x0F,
    REG_XBAR_PIN_MAP    = 0x10,
    REG_XBAR_CTRL       = 0x11,
    REG_CORE0_TX_FIFO   = 0x12,
    REG_CORE0_RX_FIFO   = 0x13,
    REG_CORE1_TX_FIFO   = 0x14,
    REG_CORE1_RX_FIFO   = 0x15,
    REG_CORE0_EXEC_CTRL = 0x16,
    REG_CORE0_SHIFT_CTL = 0x17,
    REG_CORE0_PIN_BASE  = 0x18,
    REG_CORE0_PIN_SIDE  = 0x19,
    REG_CORE0_PIN_WIDTH = 0x1A,
    REG_CORE1_EXEC_CTRL = 0x1B,
    REG_CORE1_SHIFT_CTL = 0x1C,
    REG_CORE1_PIN_BASE  = 0x1D,
    REG_CORE1_PIN_SIDE  = 0x1E,
    REG_CORE1_PIN_WIDTH = 0x1F,
    REG_IRQ_FLAGS       = 0x20,
    REG_CORE0_CRC_VAL   = 0x21,
    REG_CORE1_CRC_VAL   = 0x22
} asic_reg_t;

static inline void asic_cs_select(void) {
    gpio_put(ASIC_PIN_CS_N, 0);
}

static inline void asic_cs_deselect(void) {
    gpio_put(ASIC_PIN_CS_N, 1);
}

void asic_host_init(void) {
    spi_init(ASIC_SPI_INST, ASIC_SPI_BAUD_HZ);
    spi_set_format(ASIC_SPI_INST, 8, SPI_CPOL_0, SPI_CPHA_0, SPI_MSB_FIRST);

    gpio_set_function(ASIC_PIN_MISO, GPIO_FUNC_SPI);
    gpio_set_function(ASIC_PIN_SCLK, GPIO_FUNC_SPI);
    gpio_set_function(ASIC_PIN_MOSI, GPIO_FUNC_SPI);

    gpio_init(ASIC_PIN_CS_N);
    gpio_set_dir(ASIC_PIN_CS_N, GPIO_OUT);
    gpio_put(ASIC_PIN_CS_N, 1);

    gpio_init(ASIC_PIN_RST_N);
    gpio_set_dir(ASIC_PIN_RST_N, GPIO_OUT);
    gpio_put(ASIC_PIN_RST_N, 0);
    sleep_us(10);
    gpio_put(ASIC_PIN_RST_N, 1);
}

void asic_write_reg8(asic_reg_t addr, uint8_t value) {
    uint8_t buf[2] = {(uint8_t)(SPI_CMD_WRITE_REG | (addr & 0x3Fu)), value};
    asic_cs_select();
    spi_write_blocking(ASIC_SPI_INST, buf, 2);
    asic_cs_deselect();
}

void asic_write_reg16(asic_reg_t addr, uint16_t value) {
    uint8_t buf[3] = {
        (uint8_t)(SPI_CMD_WRITE_REG | (addr & 0x3Fu)),
        (uint8_t)(value & 0xFFu),
        (uint8_t)((value >> 8) & 0xFFu)
    };
    asic_cs_select();
    spi_write_blocking(ASIC_SPI_INST, buf, 3);
    asic_cs_deselect();
}

uint8_t asic_read_reg8(asic_reg_t addr) {
    uint8_t tx[2] = {(uint8_t)(SPI_CMD_READ_REG | (addr & 0x3Fu)), 0x00};
    uint8_t rx[2] = {0};
    asic_cs_select();
    spi_write_read_blocking(ASIC_SPI_INST, tx, rx, 2);
    asic_cs_deselect();
    return rx[1];
}

uint16_t asic_read_reg16(asic_reg_t addr) {
    uint8_t tx[3] = {(uint8_t)(SPI_CMD_READ_REG | (addr & 0x3Fu)), 0x00, 0x00};
    uint8_t rx[3] = {0};
    asic_cs_select();
    spi_write_read_blocking(ASIC_SPI_INST, tx, rx, 3);
    asic_cs_deselect();
    return (uint16_t)rx[1] | ((uint16_t)rx[2] << 8);
}

/**
 * Burst-load up to 32 18-bit ISA v2.0 instructions into Core 0 or Core 1.
 */
void asic_load_program(uint8_t core_id, uint8_t start_addr, const uint32_t *words, size_t count) {
    uint8_t hdr = (uint8_t)(SPI_CMD_WRITE_IMEM | ((core_id & 1u) << 5) | (start_addr & 0x1Fu));
    asic_cs_select();
    spi_write_blocking(ASIC_SPI_INST, &hdr, 1);
    for (size_t i = 0; i < count; i++) {
        uint32_t w = words[i] & 0x3FFFFu;
        uint8_t bytes[3] = {
            (uint8_t)(w & 0xFFu),
            (uint8_t)((w >> 8) & 0xFFu),
            (uint8_t)((w >> 16) & 0x03u)
        };
        spi_write_blocking(ASIC_SPI_INST, bytes, 3);
    }
    asic_cs_deselect();
}

/**
 * Autonomous Zero-Wire Dual-Core Self-Test (Core 0 TX -> Core 1 RX via LOOPBACK_01).
 * Returns true if 0xA55A passes internal silicon loopback cleanly.
 */
bool asic_run_self_test(void) {
    /* Core 0 TX (loopback_dual.pasm), Core 1 RX */
    static const uint32_t tx_prog[] = {
        0x00601u, 0x00480u, 0x00780u, 0x0062Fu, 0x01301u, 0x00044u, 0x01E01u
    };
    static const uint32_t rx_prog[] = {
        0x001C0u, 0x0062Fu, 0x00740u, 0x01D42u, 0x01201u, 0x00044u, 0x00420u, 0x00000u
    };

    asic_write_reg8(REG_SYS_CTRL, 0x0C); /* Soft reset both cores */
    asic_load_program(0, 0, tx_prog, sizeof(tx_prog) / sizeof(tx_prog[0]));
    asic_load_program(1, 0, rx_prog, sizeof(rx_prog) / sizeof(rx_prog[0]));

    asic_write_reg16(REG_CORE0_EXEC_CTRL, (6u << 5) | 1u);
    asic_write_reg16(REG_CORE1_PIN_BASE, (10u << 10) | (12u << 5) | 12u);
    asic_write_reg16(REG_CORE1_SHIFT_CTL, (1u << 13) | (1u << 12) | 16u);
    asic_write_reg8(REG_XBAR_CTRL, 0x09); /* LOOPBACK_01 | BYPASS_PADS */

    asic_write_reg16(REG_CORE0_TX_FIFO, 0xA55Au);
    asic_write_reg8(REG_SYS_CTRL, 0x03); /* Enable both cores */

    sleep_us(20);
    uint16_t rx_word = asic_read_reg16(REG_CORE1_RX_FIFO);
    return (rx_word == 0xA55Au);
}

int main(void) {
    stdio_init_all();
    asic_host_init();

    bool ok = asic_run_self_test();
    printf("U-PLSE ASIC Self-Test (Internal Loopback 0xA55A): %s\n", ok ? "PASS" : "FAIL");
    while (true) {
        tight_loop_contents();
    }
}
