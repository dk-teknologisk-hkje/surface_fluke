===============================================================================
 SURFACE TEMPERATURE CALIBRATOR  -  surface_fluke_gui
===============================================================================
Heater -> heating block (Eurotherm PV) -> calibration block (TC1-TC4) -> surface.
Surface temperature = linear extrapolation of the TC readings to x = 0.

RUN        python surface_fluke_gui.py
REQUIRES   pip install minimalmodbus pyserial matplotlib      (Windows only)
           (config.ini is found in the same folder as the scripts)
Never run the GUI and the helper scripts at the same time (shared COM ports).

-------------------------------------------------------------------------------
FILES
-------------------------------------------------------------------------------
  surface_fluke_gui.py  GUI entry point (layout, buttons, console, dialogs)
  controller.py         Logic: sampler thread, commands, saving, mirroring
  surface.py            TC correction, surface fit, trend, T_goal, power limit
  eurotherm32.py        Eurotherm 32xx driver + software ramp
  sequence.py           Sequence parser + state machine
  datalogger.py         Run numbering + data file writer
  gui_plot.py           Trace plot + T(x) fit plot
  schematic.py          Schematic tab
  simulator.py          Simulated instruments (test mode)
  config.py / config.ini  Settings
  state.ini             Auto-saved PV_factor (created by the program)
  eurotherm_regscan.py  Register finder (READ ONLY): list / snap / diff
  eurotherm_setup.py    Manual Eurotherm setup without front panel (writes
                        with confirmation + read-back)
  Copied unchanged from carbolite_fluke: fluke.py, diaglog.py, ui_bridge.py

-------------------------------------------------------------------------------
PARAMETERS (also in the 'h' help)
-------------------------------------------------------------------------------
  T_goal     surface-temperature goal
  T_goal(PV) estimate of T_goal using PV
  SPact      set-point of the heating block (active setpoint)
  PV         actual value of the heating block
  T_surf     extrapolated surface temperature
  u_surf     standard uncertainty of T_surf

-------------------------------------------------------------------------------
CONTROL CONCEPT
-------------------------------------------------------------------------------
  T_goal = PV - m*(PV - T_lab)
  Setpoint = (T_goal - m*T_lab) / (1 - m)
  - 'sp' and sequence steps give T_goal; the Eurotherm setpoint is calculated.
  - Ramp rate is always C/min of the Eurotherm SETPOINT (not of T_goal).
  - m (PV_factor) must be <= 0.9. Any change (also 'auto') is saved in
    state.ini and used at the next startup; config.ini PV_factor is only the
    initial value.
  - 'PV_factor auto' is a one-off: m so that T_goal = T_surface (from the
    latest output row). Needs |PV - T_lab| >= 5 C.
  - T_lab (ambient, default 20 C) is set in [run].

-------------------------------------------------------------------------------
SURFACE CALCULATION AND UNCERTAINTY
-------------------------------------------------------------------------------
  Correction per channel (config.ini c0-c3):
      T = Traw + c0 + c1*Traw + c2*Traw^2 + c3*Traw^3
  Only the corrected T is displayed, plotted, fitted and saved.
  Fit (unweighted):  T = a + b*x,  T_surface = a   (x in mm, surface = 0,
  depths negative below the surface).
    n >= 3 : fit_std = sqrt(SSR/(n-2)); surf_std (u_fit) = standard error of a
    n = 1,2: surf_std = surf_std_default (config.ini [run], 0.1 C);
             fit_std = NaN
  u_surf = sqrt(u_fit^2 + u_cal_avg^2)
    u_fit      = surf_std (extrapolation uncertainty); fit_std NOT included
    u_cal_avg  = mean u_cal of the enabled surface TCs
  If a surface TC is NaN the fit is NOT updated and TC_error = 1.
  Trend: slope of T_surface over a running window (trend_window_s, 120 s),
  C/min.  'average n' averages the TCs over n samples before the fit.
  Channel mapping: TC1 = ch216 (-2.5 mm), TC2 = ch217 (-8), TC3 = ch218
  (-13.4), TC4 = ch219 (-19), TC_heater = ch211 (not in the fit).

  Channel options in config.ini ([channel_XXX]):
    label, depth_mm, enabled (true/false), u_cal (C, standard uncertainty),
    c0-c3.  Disabled channels are not scanned, fitted, plotted or saved.
    The heater channel (role = heater) ignores 'enabled' (protection).

-------------------------------------------------------------------------------
HEATER PROTECTION (TC_heater, ch 211)
-------------------------------------------------------------------------------
  Power limit (OP.Hi) = heater_power_max (default 80 %) up to T_heater_cutoff
  (600 C), falling linearly to 0 % at T_heater_max (700 C), written to the
  controller every scan when it changes by >= 0.5 %.
  - output_limit_register must be set (found: 30). If empty, the output is
    forced OFF above T_heater_max instead (warning at startup).
  - Output is also forced OFF after heater_bad_reads (5) invalid TC_heater
    readings or when T_heater >= T_heater_max.
  - After a cut-off the output stays OFF until you press Heater ON (refused
    while T_heater is still above the cutoff).
  - GUI flags: HEATER WARN (above cutoff), HEATER LOCKED (cut-off active).
  - At exit (Exit button / closing the window) the output is set to standby
    and OP.Hi is written as 0. Setpoint is left as is. After exit, use
    'eurotherm_setup.py limit 30' (or similar) before heating manually.
    A crash or power failure does NOT switch the output off.
  Setpoint limits: setpoint_max 500, setpoint_hard_max 600.

-------------------------------------------------------------------------------
EUROTHERM REGISTERS (verified on this unit)
-------------------------------------------------------------------------------
  PV 1, target SP 2, output power 3, working SP 5, PB 6, Ti 8, Td 9,
  OP.Hi 30 (confirmed by write/read-back), OP.Lo 31, mode 199 (0=auto,
  1=standby), autotune 270 (NOT yet verified).
  Decimals: temp_decimals = 1, power_decimals = 1.
  PID values (PB/Ti/Td) are read/written as raw integers; their resolution
  has not been verified against the front panel.
  Each key may appear only ONCE in config.ini (duplicates give a parse error).

  Helper scripts (close the GUI first):
    python eurotherm_regscan.py list | snap a.json | diff a.json
    python eurotherm_setup.py status | on | off | sp <C> | limit <%> |
                              at on | at off

-------------------------------------------------------------------------------
GUI
-------------------------------------------------------------------------------
  Tabs:
   Trace      T_goal set (grey dashed), SPact (black solid), PV (orange
              dashed), T surface (red solid, thick), T heater (orange
              dotted). Y-scale row, Window selector, From now.
   T(x) fit   Latest fit_history_n fits: points, fitted lines, T surface
              (square); newest bold.  Command 'plot_fit' selects this tab.
   Schematic  Drawn side view of the blocks. TC1-TC4 probes extend to the
              block centre, with live values. T surface +/- std (3 decimals),
              PV, T_heater and power.
  Status lines:
   1. T surf +/- std (3 dec), fit sd, u_surf, trend, n
   2. time, T_goal (set), T_goal(PV), SPact, PV, Power (limit), T_heater
   3. TC1-TC4 corrected values
   4. Seq line (T_goal set, m, sequence state)
   5. Saving path
   Flags (right): TEST, RAMP, REC, AUTOTUNE, HEATER WARN, HEATER LOCKED,
   TC ERR.
  Buttons: T_goal Set, Ramp / Stop ramp, PV_factor Set / PV_factor auto,
  Heater ON / OFF, Save / Stop save, Run seq, Next step, Cancel seq, Plot
  mode, Window, From now, Exit.
  Text size: FS and FS_CONSOLE at the top of surface_fluke_gui.py (reduce
  FS + 3 for the first status line if it is clipped).

-------------------------------------------------------------------------------
COMMANDS (console; Up/Down recalls history)
-------------------------------------------------------------------------------
  sp <T_goal>              set T_goal (setpoint calculated, ramp cancelled)
  sramp <T_goal> <rate>    software ramp, rate = C/min of the setpoint
  sstop                    stop ramp
  PV_factor <m> | auto     set m (<= 0.9) / one-off auto
  average <n>              average n samples before the fit (default 1)
  pid                      read PB, Ti, Td
  pid <PB> <Ti> <Td>       write PID (confirmation + read-back)
  pid auto                 start controller autotune (refused during
                           sequence/ramp; result only logged); 'pid stop'
                           aborts
  on | off                 heater output (AUTO / standby)
  ShowCal [ch [Traw]]      validation: Traw, c0-c3, DeltaT, T per channel.
                           ch = channel number or label. Without Traw the
                           measured (raw) value is used (recovered by
                           inverting the polynomial); without ch all
                           channels are listed.
  ShowSurface              validation: corrected TC values, x, u_cal, n,
                           T surface, fit sd, u_fit, u_cal_avg and
                           T surface +/- u_surf (latest output row)
  seq [n] | next sp | cancel seq
  save | stopsave
  plot <off|snapshot|live> [now] | plot_fit
  silent | verbose | 1     console row output
  mode | h | q             (q cancels a running sequence first)

-------------------------------------------------------------------------------
SEQUENCE FILE  (sequence*.txt in the sequence folder)
-------------------------------------------------------------------------------
  One step per line (tab / space / comma delimited), '#' = comment:
      T_goal  ramp  surf_tol  trend_tol  std_tol  time_min
  ramp      C/min of the setpoint (0 = instant step)
  surf_tol  max |T_surface - T_goal| (C)
  trend_tol max |trend| (C/min)
  std_tol   max surface st dev (C); ignored if n < 3
  time_min  hold time after tolerances are met
  Settled = all tolerances met and TC_error = 0. If not settled within
  stability_limit_hr (5 h) the step goes to measuring anyway.
  'seq n' repeats the file n times (new data file per repeat, same run no.).
  Example:
      # T_goal ramp surf_tol trend_tol std_tol time_min
      50   5  0.5  0.05  0.05  30
      100  5  0.5  0.05  0.05  30
      150  5  0.5  0.05  0.05  30
      200  5  0.5  0.05  0.05  30
  Tip: run 'PV_factor auto' at a stable temperature first, otherwise
  surf_tol may never be met.

-------------------------------------------------------------------------------
DATA FILES  (yyyy-mm-dd_HHMM_run_XXXX_SurfCalRef.txt, tab delimited)
-------------------------------------------------------------------------------
  Datetime ramping T_goal_set T_goal setpoint_active PV ramp_Cmin power_pct
  T_surface fit_std T_surface_std T_surface_u trend_Cmin n_used TC_error
  + one column per enabled Fluke channel (corrected T)
  T_surface_std = u_fit; T_surface_u = u_surf (combined uncertainty).
  Failed readings are written as NaN.
  Run numbering also recognises older *_ref.txt files.
  Folders (config.ini [paths]):
    data    C:\Data\SurfaceCalibrator
    log     C:\Data\SurfaceCalibrator\Log   (diagnostic log per session)
    seq     L:\LAB2F_MET\Fosfortermometri\SurfaceCalibrator\Sequences
    mirror  L:\LAB2F_MET\Fosfortermometri\SurfaceCalibrator\Data
  Mirroring: every mirror_interval_min (20) while saving (only if the source
  is newer/larger; failures are only logged) and, on request, at the end of
  a sequence or after cancel with data kept.

-------------------------------------------------------------------------------
FLUKE 1586A
-------------------------------------------------------------------------------
  Sensor type (N), coefficients, reference junction and unit are set
  MANUALLY on the instrument. The program only sends *CLS/ABORt, sets the
  speed (MEDIUM) and defines the scan list (enabled channels).
  Bad/empty replies trigger reconnect-retry; repeated failures trigger a
  watchdog reconnect. If it locks up, power-cycle the Fluke.

-------------------------------------------------------------------------------
TEST MODE
-------------------------------------------------------------------------------
  [run] test_mode = true, test_speedup = 30: simulated instruments, no COM
  ports, data in <data_folder>\test_data, no mirroring. Set to false for
  real use.

-------------------------------------------------------------------------------
COMMISSIONING / TROUBLESHOOTING
-------------------------------------------------------------------------------
  - Test the soft limit: temporarily set T_heater_cutoff = 30 and
    T_heater_max = 60, run, check OP.Hi falls (eurotherm_setup.py status),
    then restore 600 / 700.
  - Autotune (270) and PID units are unverified: test only with a safe setup.
  - 'DuplicateOptionError' on startup: a key is listed twice in config.ini.
  - IndentationError after pasting code: check 4-space indents, no tabs;
    verify with  python -m py_compile controller.py
  - Run scripts from the project folder (cd /d "L:\...\surface_fluke") or
    give the full path.
  - Data files now have an extra column (T_surface_u): check analysis
    scripts that read columns by position.
  - The diagnostic log is still named carbolite_fluke_*.log; change prefix
    in diaglog.py if wanted.
===============================================================================