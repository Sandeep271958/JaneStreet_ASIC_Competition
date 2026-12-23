create_clock -name clk -period 13.5 [get_ports clk]
set_clock_uncertainty -setup 0.25 [get_clocks clk]
set_clock_uncertainty -hold  0.08 [get_clocks clk]
set_clock_transition 0.15 [get_clocks clk]

# Async-assert / sync-release 2-FF reset synchronizer (rst_sync_pipe):
# rst_n fans out ONLY to rst_sync_pipe[1:0] async RESET_B pins; synchronous
# reset release via rst_sync_n (rst_sync_pipe[1]/Q) is fully timed across P&R.
set_false_path -from [get_ports rst_n]
set_input_delay -clock clk -max 2.70 [get_ports {ui_in[*] uio_in[*] ena rst_n}]
set_input_delay -clock clk -min 0.5 [get_ports {ui_in[*] uio_in[*] ena rst_n}]

# Registered glitch-free crossbar & Host MISO pad outputs
set_output_delay -clock clk -max 2.70 [get_ports {uo_out[*] uio_out[*] uio_oe[*]}]
set_output_delay -clock clk -min 0.5 [get_ports {uo_out[*] uio_out[*] uio_oe[*]}]

# Explicit DRC limits: fanout=8 matches the sg13cmos5l Liberty max_fanout=8
# limit (avoiding unnecessary 8-bit bus buffer trees in GPL), while max_transition=1.0 ns
# (derated by 25% GPL / 30% GRT in multi-corner P&R -> ~0.70-0.75 ns in nom_slow) keeps
# slow-corner (1.08V, 125C) transitions safely below IHP Liberty max_transition without
# triggering excessive design-repair buffer bloat across all 3 corners.
set_max_fanout 8 [current_design]
set_max_transition 1.0 [current_design]

# Pin-scoped SRAM output capacitance guard (P&R only; signoff uses Liberty 0.064 pF / 0.595 ns):
# Force near-macro A_DOUT buffering; SRAM input pins inherit native Liberty 0.595 ns slow / 0.380 ns
# fast max_transition limits scaled by DESIGN_REPAIR_MAX_SLEW_PCT / GRT_DESIGN_REPAIR_MAX_SLEW_PCT.
set sram_dout_pins [get_pins -quiet {u_sram_imem0/A_DOUT* u_sram_imem1/A_DOUT* u_sram_trace/A_DOUT*}]
if {[llength $sram_dout_pins] > 0} {
    set_max_capacitance 0.025 $sram_dout_pins
}
