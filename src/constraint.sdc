# Tiny Tapeout IHP 130nm CMOS5L (ihp-sg13cmos5l) Timing Constraints for tt_um_sandeep271958_uplse
# Nominal system clock: 60.0 MHz (period = 16.667 ns, RP2350 carrier 120 MHz / 2)

create_clock -name clk -period 16.667 [get_ports clk]
set_clock_uncertainty -setup 0.25 [get_clocks clk]
set_clock_uncertainty -hold  0.08 [get_clocks clk]
set_clock_transition 0.15 [get_clocks clk]

# Async-assert / sync-release 2-FF reset synchronizer (rst_sync_pipe):
# rst_n fans out ONLY to rst_sync_pipe[1:0] async RESET_B pins; synchronous
# reset release via rst_sync_n (rst_sync_pipe[1]/Q) is fully timed at 60 MHz.
set_false_path -from [get_ports rst_n]
set_input_delay -clock clk -max 3.333 [get_ports {ui_in[*] uio_in[*] ena rst_n}]
set_input_delay -clock clk -min 0.5 [get_ports {ui_in[*] uio_in[*] ena rst_n}]

# Registered glitch-free crossbar & Host MISO pad outputs
set_output_delay -clock clk -max 3.333 [get_ports {uo_out[*] uio_out[*] uio_oe[*]}]
set_output_delay -clock clk -min 0.5 [get_ports {uo_out[*] uio_out[*] uio_oe[*]}]
set_load 0.01 [get_ports {uo_out[*] uio_out[*] uio_oe[*]}]

# Match sg13cmos5l Liberty max_fanout=8 at sign-off
set_max_fanout 8 [current_design]
