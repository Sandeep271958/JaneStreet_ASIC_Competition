# Cocotb Simulation & Gate-Level Verification Makefile
# Supports SIM=icarus, SIM=verilator, and GATES=yes (post-layout GLS with SDF)

SIM ?= icarus
TOPLEVEL_LANG ?= verilog

SRC_DIR ?= $(PWD)/../src
PROJECT_SOURCES := \
	tt_um_top.v \
	pe_fifo.sv \
	pe_shifter.sv \
	pe_core.sv \
	pe_plse.sv \
	pe_crossbar.sv \
	pe_host_spi.sv

ifneq ($(GATES),yes)
	# RTL Simulation
	SIM_BUILD = sim_build/rtl
	VERILOG_SOURCES += $(addprefix $(SRC_DIR)/,$(PROJECT_SOURCES))
	ifeq ($(SIM),icarus)
		COMPILE_ARGS += -g2012
	endif
	ifeq ($(SIM),verilator)
		EXTRA_ARGS += --Wall --x-initial unique --x-assign unique
	endif
else
	# Gate-Level Simulation (GLS)
	SIM_BUILD = sim_build/gl
	COMPILE_ARGS += -DGL_TEST -DFUNCTIONAL -DSIM
	VERILOG_SOURCES += $(PDK_ROOT)/ihp-sg13cmos5l/libs.ref/sg13cmos5l_io/verilog/sg13cmos5l_io.v
	VERILOG_SOURCES += $(PDK_ROOT)/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/verilog/sg13cmos5l_stdcell.v
	VERILOG_SOURCES += $(PWD)/../runs/wokwi/final/pnl/tt_um_top.pnl.v
endif

TOPLEVEL = tt_um_top
MODULE ?= test_core,test_plse,test_uart,test_spi,test_i2c,test_usb,test_protocols

ifeq ($(WAVES),1)
	EXTRA_ARGS += --trace --trace-fst
	PLUSARGS += +vcd
endif

export PYTHONPATH := $(PWD):$(PWD)/../assembler:$(PYTHONPATH)

include $(shell cocotb-config --makefiles)/Makefile.sim
