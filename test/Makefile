# Cocotb Simulation & Gate-Level Verification Makefile
# Supports SIM=verilator (RTL SV2012), SIM=icarus, and GATES=yes (post-layout GLS)

TOPLEVEL_LANG ?= verilog

SIM ?= icarus

SRC_DIR ?= $(PWD)/../src
PROJECT_SOURCES := \
	tt_um_sandeep271958_uplse.v \
	pe_fifo.sv \
	pe_shifter.sv \
	pe_fetch.sv \
	pe_core.sv \
	pe_plse.sv \
	pe_crossbar.sv \
	pe_host_spi.sv \
	pe_trace.sv \
	pe_assert.sv \
	pe_prng.sv

SRAM_SIM_SOURCES := \
	$(PWD)/sram_model/RM_IHPSG13_1P_512x32_c2_bm_bist.v \
	$(PWD)/sram_model/RM_IHPSG13_1P_core_behavioral_bm_bist.v

ifneq ($(GATES),yes)
	# RTL Simulation
	SIM_BUILD = sim_build/rtl
	VERILOG_SOURCES += $(SRAM_SIM_SOURCES) $(addprefix $(SRC_DIR)/,$(PROJECT_SOURCES))
	COMPILE_ARGS += -DSIM -DFUNCTIONAL
	ifeq ($(SIM),icarus)
		COMPILE_ARGS += -g2012
	endif
	ifeq ($(SIM),verilator)
		EXTRA_ARGS += --no-timing -DSIM -DFUNCTIONAL -Wall -Wno-DECLFILENAME -Wno-STMTDLY -Wno-TIMESCALEMOD -Wno-UNUSEDSIGNAL --x-initial unique --x-assign unique
	endif
else
	# Gate-Level Simulation (GLS) — compatible with Tiny Tapeout tt-gds-action/gl_test
	SIM_BUILD = sim_build/gl
	COMPILE_ARGS += -DGL_TEST -DFUNCTIONAL -DSIM
	PDK ?= ihp-sg13cmos5l
	PDK_CELL_PREFIX = $(patsubst ihp-%,%,$(PDK))
	PDK_LIBS_REF = $(PDK_ROOT)/$(PDK)/libs.ref
	VERILOG_SOURCES += $(SRAM_SIM_SOURCES)
	VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_io/verilog/$(PDK_CELL_PREFIX)_io.v
	VERILOG_SOURCES += $(wildcard $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_udp.v)
	VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_stdcell.v

	ifneq ($(wildcard $(PWD)/gate_level_netlist.v),)
		VERILOG_SOURCES += $(PWD)/gate_level_netlist.v
	else ifneq ($(wildcard $(PWD)/../runs/wokwi/final/nl/tt_um_sandeep271958_uplse.nl.v),)
		VERILOG_SOURCES += $(PWD)/../runs/wokwi/final/nl/tt_um_sandeep271958_uplse.nl.v
	else
		VERILOG_SOURCES += $(PWD)/../runs/wokwi/final/pnl/tt_um_sandeep271958_uplse.pnl.v
	endif
endif

TOPLEVEL = tt_um_sandeep271958_uplse
MODULE ?= test_core,test_plse,test_uart,test_spi,test_i2c,test_usb,test_protocols,test_t31_fsm_lut,test_t33_cdr_destuff_crc32,test_t34a_generic_faults,test_t34b_wire_mem,test_t34c_assert,test_t34d_prng,test_v36_silicon_batch
COCOTB_TEST_MODULES ?= $(MODULE)

ifeq ($(WAVES),1)
	EXTRA_ARGS += --trace --trace-fst
	PLUSARGS += +vcd
endif

export GATES
export PYTHONPATH := $(PWD):$(PWD)/../assembler:$(PWD)/../tools:$(PYTHONPATH)

include $(shell cocotb-config --makefiles)/Makefile.sim
