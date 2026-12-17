# Post-CTS SRAM boundary buffering step (Project.BufferSramBoundary).
#
# Runs immediately after OpenROAD.ResizerTimingPostCTS via "+OpenROAD.ResizerTimingPostCTS"
# in src/config.json.
#
# Purpose:
#   1. Pass 1: Insert and LOCK dedicated fanout-1 sg13cmos5l_buf_4 buffers right
#      north of every active SRAM signal input (A_MEN, A_WEN, A_REN, A_ADDR[*],
#      A_DIN[*]) and A_DOUT[*] output pin (y = my1 + 8 um, max_displacement {40 12}).
#      Eliminates RSZ/slew/0.064 pF cap violations on SRAM pins.
#   2. Pass 2: Insert unlocked, repairable sg13cmos5l_buf_2 pre-buffers on SRAM
#      input paths, staggered across three north rows (my1 + 24/32/40 um) so
#      RepairDesignPostGRT can buffer long upstream nets without stacking a
#      360-buffer congestion wall directly on the SRAM pin face.

source $::env(SCRIPTS_DIR)/openroad/common/io.tcl
read_current_odb

set buf_master_name "sg13cmos5l_buf_4"
set buf_master [$::db findMaster $buf_master_name]
if { $buf_master eq "NULL" } {
    puts stderr "\[ERROR\] BufferSramBoundary: master '$buf_master_name' not found."
    exit 1
}

set mterm_a [$buf_master findMTerm "A"]
set mterm_x [$buf_master findMTerm "X"]
if { $mterm_a eq "NULL" || $mterm_x eq "NULL" } {
    puts stderr "\[ERROR\] BufferSramBoundary: master '$buf_master_name' missing A or X mterm."
    exit 1
}

set prebuf_master_name "sg13cmos5l_buf_2"
set prebuf_master [$::db findMaster $prebuf_master_name]
if { $prebuf_master eq "NULL" } {
    puts stderr "\[ERROR\] BufferSramBoundary: master '$prebuf_master_name' not found."
    exit 1
}

set mterm_pre_a [$prebuf_master findMTerm "A"]
set mterm_pre_x [$prebuf_master findMTerm "X"]
if { $mterm_pre_a eq "NULL" || $mterm_pre_x eq "NULL" } {
    puts stderr "\[ERROR\] BufferSramBoundary: master '$prebuf_master_name' missing A or X mterm."
    exit 1
}

set core_box [$::block getCoreArea]
set core_ymax [$core_box yMax]

# Collect SRAM macros first so we never mutate block->getInsts while iterating.
set sram_macros [list]
foreach inst [$::block getInsts] {
    set master [$inst getMaster]
    if { [$master getType] eq "BLOCK" && [string match "RM_IHPSG13_1P_*" [$master getName]] } {
        lappend sram_macros $inst
    }
}

puts "\[INFO\] BufferSramBoundary: found [llength $sram_macros] SRAM macro(s)."

set created_bufs [list]
set inbuf_entries [list]
set n_in_buf 0
set n_pre_buf 0
set n_out_buf 0

foreach macro_inst $sram_macros {
    set mname [$macro_inst getName]
    set mbox [$macro_inst getBBox]
    set mx0 [$mbox xMin]
    set mx1 [$mbox xMax]
    set my1 [$mbox yMax]

    set max_y [expr {$core_ymax - int(10.0 * $::dbu)}]
    set target_y [expr {$my1 + int(8.0 * $::dbu)}]
    if { $target_y > $max_y } {
        set target_y $max_y
    }

    set clamp_x0 [expr {$mx0 + int(12.0 * $::dbu)}]
    set clamp_x1 [expr {$mx1 - int(12.0 * $::dbu)}]

    foreach iterm [$macro_inst getITerms] {
        set mterm [$iterm getMTerm]
        if { [$mterm getSigType] ne "SIGNAL" } {
            continue
        }
        set net [$iterm getNet]
        if { $net eq "NULL" } {
            continue
        }

        set pname [$mterm getName]
        set iotype [$mterm getIoType]

        set is_target_in [expr {
            $iotype eq "INPUT" && (
                [string match {A_DIN\[*\]} $pname] ||
                [string match {A_ADDR\[*\]} $pname] ||
                $pname eq "A_MEN" ||
                $pname eq "A_WEN" ||
                $pname eq "A_REN"
            )
        }]
        set is_target_out [expr {
            $iotype eq "OUTPUT" && [string match {A_DOUT\[*\]} $pname]
        }]

        if { !$is_target_in && !$is_target_out } {
            continue
        }

        set pbox [$iterm getBBox]
        set px [expr {([$pbox xMin] + [$pbox xMax]) / 2}]
        if { $px < $clamp_x0 } { set px $clamp_x0 }
        if { $px > $clamp_x1 } { set px $clamp_x1 }

        regsub -all {[^A-Za-z0-9_]} $pname "_" safe_pin
        regsub {_+$} $safe_pin "" safe_pin

        if { $is_target_in } {
            set has_active_driver 0
            set is_tie_const 0
            foreach bterm [$net getBTerms] {
                if { [$bterm getIoType] eq "INPUT" || [$bterm getIoType] eq "INOUT" } {
                    set has_active_driver 1
                }
            }
            foreach nit [$net getITerms] {
                set nmt [$nit getMTerm]
                if { [$nmt getIoType] eq "OUTPUT" } {
                    set drv_type [[[$nit getInst] getMaster] getType]
                    if { $drv_type eq "CORE_TIEHIGH" || $drv_type eq "CORE_TIELOW" } {
                        set is_tie_const 1
                    } else {
                        set has_active_driver 1
                    }
                }
            }
            if { !$has_active_driver || $is_tie_const } {
                continue
            }

            set buf_name "sram_inbuf_${mname}_${safe_pin}"
            set net_name "sram_innet_${mname}_${safe_pin}"

            set buf [odb::dbInst_create $::block $buf_master $buf_name]
            set new_net [odb::dbNet_create $::block $net_name]

            # Pass 1 connects upstream net -> dont_touch sram_inbuf -> dont_touch sram_innet -> SRAM pin
            odb::dbITerm_disconnect $iterm
            odb::dbITerm_connect [$buf getITerm $mterm_a] $net
            odb::dbITerm_connect [$buf getITerm $mterm_x] $new_net
            odb::dbITerm_connect $iterm $new_net

            $buf setLocation $px $target_y
            $buf setPlacementStatus "PLACED"

            incr n_in_buf
            lappend created_bufs [list $buf $mname $pname $px $my1]
            lappend inbuf_entries [list $buf $net $mname $safe_pin $px $my1 $max_y]
        } elseif { $is_target_out } {
            set n_loads [expr {[llength [$net getITerms]] - 1 + [llength [$net getBTerms]]}]
            if { $n_loads <= 0 } {
                continue
            }

            set buf_name "sram_outbuf_${mname}_${safe_pin}"
            set net_name "sram_outnet_${mname}_${safe_pin}"
            set buf [odb::dbInst_create $::block $buf_master $buf_name]
            set new_net [odb::dbNet_create $::block $net_name]

            odb::dbITerm_disconnect $iterm
            odb::dbITerm_connect $iterm $new_net
            odb::dbITerm_connect [$buf getITerm $mterm_a] $new_net
            odb::dbITerm_connect [$buf getITerm $mterm_x] $net

            $buf setLocation $px $target_y
            $buf setPlacementStatus "PLACED"

            incr n_out_buf
            lappend created_bufs [list $buf $mname $pname $px $my1]
        }
    }
}

puts "\[INFO\] BufferSramBoundary: Pass 1 inserted $n_in_buf input buffers and $n_out_buf output buffers (total [llength $created_bufs])."

source $::env(SCRIPTS_DIR)/openroad/common/dpl_cell_pad.tcl
remove_fillers

log_cmd detailed_placement -max_displacement [list 40 12]
check_placement -verbose

set south_count 0
set max_dist_um 0.0
foreach entry $created_bufs {
    lassign $entry buf mname pname px my1
    set bb [$buf getBBox]
    set bx [expr {([$bb xMin] + [$bb xMax]) / 2}]
    set by [$bb yMin]
    set dist_um [expr {(abs($bx - $px) + abs($by - $my1)) / double($::dbu)}]
    if { $dist_um > $max_dist_um } {
        set max_dist_um $dist_um
    }
    if { $by < $my1 } {
        incr south_count
        puts "\[WARNING\] BufferSramBoundary: [$buf getName] placed south of $mname north face (y=[format %.2f [expr {$by/double($::dbu)}]] < [format %.2f [expr {$my1/double($::dbu)}]])"
    }
    $buf setPlacementStatus "LOCKED"
}

puts "\[INFO\] BufferSramBoundary: Pass 1 locked [llength $created_bufs] buffers (south_of_pinface=$south_count, max_pin_dist=[format %.2f $max_dist_um] um)."

# Pass 2: insert unlocked, repairable sg13cmos5l_buf_2 pre-buffers on SRAM input
# paths, staggered across three north rows (my1 + 24/32/40 um) above the locked
# sram_inbuf/outbuf row so upstream nets are buffered cleanly without crowding
# the macro pin face or disturbing LOCKED boundary buffers.
foreach pentry $inbuf_entries {
    lassign $pentry buf net mname safe_pin px my1 max_y
    set prebuf_name "sram_prebuf_${mname}_${safe_pin}"
    set prenet_name "sram_preinnet_${mname}_${safe_pin}"
    set prebuf [odb::dbInst_create $::block $prebuf_master $prebuf_name]
    set prenet [odb::dbNet_create $::block $prenet_name]
    set buf_a_iterm [$buf getITerm $mterm_a]

    odb::dbITerm_disconnect $buf_a_iterm
    odb::dbITerm_connect [$prebuf getITerm $mterm_pre_a] $net
    odb::dbITerm_connect [$prebuf getITerm $mterm_pre_x] $prenet
    odb::dbITerm_connect $buf_a_iterm $prenet

    set row_offset_um [expr {24.0 + 8.0 * ($n_pre_buf % 3)}]
    set pre_target_y [expr {$my1 + int($row_offset_um * $::dbu)}]
    if { $pre_target_y > $max_y } {
        set pre_target_y $max_y
    }
    $prebuf setLocation $px $pre_target_y
    $prebuf setPlacementStatus "PLACED"
    incr n_pre_buf
}

puts "\[INFO\] BufferSramBoundary: Pass 2 placed $n_pre_buf staggered repairable pre-buffers."
log_cmd detailed_placement -max_displacement [list 120 35]
check_placement -verbose

write_views
