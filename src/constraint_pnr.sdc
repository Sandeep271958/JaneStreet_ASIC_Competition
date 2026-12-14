create_clock -name clk -period 12.0 [get_ports clk]
set_clock_uncertainty -setup 0.25 [get_clocks clk]
set_clock_uncertainty -hold  0.08 [get_clocks clk]
set_clock_transition 0.15 [get_clocks clk]

# Async-assert / sync-release 2-FF reset synchronizer (rst_sync_pipe):
# rst_n fans out ONLY to rst_sync_pipe[1:0] async RESET_B pins; synchronous
# reset release via rst_sync_n (rst_sync_pipe[1]/Q) is fully timed across P&R.
set_false_path -from [get_ports rst_n]
set_input_delay -clock clk -max 2.4 [get_ports {ui_in[*] uio_in[*] ena rst_n}]
set_input_delay -clock clk -min 0.5 [get_ports {ui_in[*] uio_in[*] ena rst_n}]

# Registered glitch-free crossbar & Host MISO pad outputs
set_output_delay -clock clk -max 2.4 [get_ports {uo_out[*] uio_out[*] uio_oe[*]}]
set_output_delay -clock clk -min 0.5 [get_ports {uo_out[*] uio_out[*] uio_oe[*]}]

# Explicit DRC limits: fanout=7 leaves 1-load headroom for post-GRT/DRT antenna diodes
# within the sg13cmos5l Liberty max_fanout=8 limit; stdcells use 1.5 ns global max_transition
# while IHP 512x32 SRAM pins inherit their stricter Liberty limits (0.595 ns slew, 0.064 pF cap).
set_max_fanout 7 [current_design]
set_max_transition 1.5 [current_design]

# Pin-scoped SRAM electrical guards (P&R only; signoff uses official Liberty 0.064 pF / 0.595 ns):
# Force near-macro A_DOUT buffering and crisp A_MEN/A_WEN/A_REN/A_ADDR/A_DIN slews after hold insertion.
set sram_dout_pins [get_pins -quiet {u_sram_imem0/A_DOUT* u_sram_imem1/A_DOUT* u_sram_trace/A_DOUT*}]
if {[llength $sram_dout_pins] > 0} {
    set_max_capacitance 0.030 $sram_dout_pins
}
set sram_in_pins [get_pins -quiet {u_sram_imem0/A_MEN u_sram_imem0/A_WEN u_sram_imem0/A_REN u_sram_imem0/A_ADDR* u_sram_imem0/A_DIN* u_sram_imem1/A_MEN u_sram_imem1/A_WEN u_sram_imem1/A_REN u_sram_imem1/A_ADDR* u_sram_imem1/A_DIN* u_sram_trace/A_MEN u_sram_trace/A_REN u_sram_trace/A_ADDR*}]
if {[llength $sram_in_pins] > 0} {
    set_max_transition 0.30 $sram_in_pins
}
