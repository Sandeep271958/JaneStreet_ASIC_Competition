create_clock -name clk -period 11.5 [get_ports clk]
set_clock_uncertainty -setup 0.25 [get_clocks clk]
set_clock_uncertainty -hold  0.12 [get_clocks clk]
set_clock_transition 0.15 [get_clocks clk]

# Async-assert / sync-release 2-FF reset synchronizer (rst_sync_pipe):
# rst_n fans out ONLY to rst_sync_pipe[1:0] async RESET_B pins; synchronous
# reset release via rst_sync_n (rst_sync_pipe[1]/Q) is fully timed across P&R.
set_false_path -from [get_ports rst_n]
set_input_delay -clock clk -max 2.3 [get_ports {ui_in[*] uio_in[*] ena}]
set_input_delay -clock clk -min 0.5 [get_ports {ui_in[*] uio_in[*] ena}]

# Registered glitch-free crossbar & Host MISO pad outputs
set_output_delay -clock clk -max 2.3 [get_ports {uo_out[*] uio_out[*] uio_oe[*]}]
set_output_delay -clock clk -min 0.5 [get_ports {uo_out[*] uio_out[*] uio_oe[*]}]
