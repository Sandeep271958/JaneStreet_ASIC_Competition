# Tiny Tapeout IHP 130nm CMOS5L (sg13g2) Timing Constraints for tt_um_top
# Nominal system clock: 48.0 MHz (period = 20.833 ns)

create_clock -name clk -period 20.833 [get_ports clk]
set_clock_uncertainty 0.25 [get_clocks clk]
set_clock_transition 0.15 [get_clocks clk]

# Synchronous reset and slow enable control
set_false_path -from [get_ports rst_n]
set_input_delay -clock clk -max 4.0 [get_ports {ui_in[*] uio_in[*] ena}]
set_input_delay -clock clk -min 0.5 [get_ports {ui_in[*] uio_in[*] ena}]

# Registered glitch-free crossbar pad outputs
set_output_delay -clock clk -max 4.0 [get_ports {uo_out[*] uio_out[*] uio_oe[*]}]
set_output_delay -clock clk -min 0.5 [get_ports {uo_out[*] uio_out[*] uio_oe[*]}]
set_load 0.05 [get_ports {uo_out[*] uio_out[*] uio_oe[*]}]
