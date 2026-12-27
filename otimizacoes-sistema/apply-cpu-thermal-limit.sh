#!/bin/sh
# Desativa Turbo Boost (evita picos de 3.3 GHz)
if [ -w /sys/devices/system/cpu/intel_pstate/no_turbo ]; then
  echo 1 > /sys/devices/system/cpu/intel_pstate/no_turbo || true
fi

# Limita frequencia maxima a 2.6 GHz (clock base maximo sem Turbo) em todos os nucleos
for f in /sys/devices/system/cpu/cpu*/cpufreq/scaling_max_freq; do
  [ -w "$f" ] && echo 2600000 > "$f" || true
done
exit 0
