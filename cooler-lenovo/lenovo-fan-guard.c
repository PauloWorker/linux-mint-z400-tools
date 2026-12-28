/*
 * lenovo-fan-guard — Daemon leve em C para controle automatico do cooler Lenovo IdeaPad.
 *
 * Quando a CPU encosta em 2.6 GHz (>= 2500 MHz) ou temperatura >= 74 C:
 *   -> ativa fan_mode = 4 (Efficient Thermal Dissipation / ventilacao reforcada)
 * Quando volta abaixo de 2200 MHz e < 66 C por 15 segundos seguidos:
 *   -> retorna fan_mode = 1 (Standard / silencioso equilibrado)
 *
 * Modos manuais opcionais via /var/lib/lenovo-fan-guard/mode:
 *   auto | forte | padrao | silencioso
 */

#define _POSIX_C_SOURCE 200809L

#include <errno.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <syslog.h>
#include <time.h>
#include <unistd.h>

#define FAN_MODE_PATH "/sys/bus/platform/drivers/ideapad_acpi/VPC2004:00/fan_mode"
#define MODE_FILE     "/var/lib/lenovo-fan-guard/mode"
#define STATUS_FILE   "/run/lenovo-fan-guard.status"

#define HIGH_FREQ_KHZ 2500000L /* dispara ao encostar nos 2.6 GHz */
#define LOW_FREQ_KHZ  2200000L /* histerese para voltar ao padrao */
#define HIGH_TEMP_MC  74000L   /* 74.0 C */
#define LOW_TEMP_MC   66000L   /* 66.0 C */
#define COOLDOWN_SECS 15       /* tempo minimo frio antes de reduzir */
#define POLL_SECS     2

static volatile sig_atomic_t g_stop = 0;

static void handle_signal(int sig) {
    (void)sig;
    g_stop = 1;
}

static long read_long_file(const char *path, long fallback) {
    FILE *f = fopen(path, "r");
    if (!f) return fallback;
    long val = fallback;
    if (fscanf(f, "%ld", &val) != 1) {
        val = fallback;
    }
    fclose(f);
    return val;
}

static long get_max_cpu_freq_khz(void) {
    long max_khz = 0;
    char path[128];
    for (int cpu = 0; cpu < 16; cpu++) {
        snprintf(path, sizeof(path), "/sys/devices/system/cpu/cpu%d/cpufreq/scaling_cur_freq", cpu);
        long khz = read_long_file(path, -1);
        if (khz < 0) break;
        if (khz > max_khz) max_khz = khz;
    }
    return max_khz;
}

static long get_pkg_temp_mc(void) {
    char type_path[128], temp_path[128], buf[64];
    long fallback_mc = 0;
    for (int z = 0; z < 16; z++) {
        snprintf(type_path, sizeof(type_path), "/sys/class/thermal/thermal_zone%d/type", z);
        FILE *f = fopen(type_path, "r");
        if (!f) break;
        if (fgets(buf, sizeof(buf), f)) {
            snprintf(temp_path, sizeof(temp_path), "/sys/class/thermal/thermal_zone%d/temp", z);
            long t = read_long_file(temp_path, 0);
            if (strstr(buf, "x86_pkg_temp")) {
                fclose(f);
                return t;
            }
            if (t > fallback_mc) fallback_mc = t;
        }
        fclose(f);
    }
    return fallback_mc;
}

static void read_user_mode(char *out, size_t size) {
    snprintf(out, size, "auto");
    FILE *f = fopen(MODE_FILE, "r");
    if (!f) return;
    char buf[32];
    if (fgets(buf, sizeof(buf), f)) {
        buf[strcspn(buf, "\r\n \t")] = '\0';
        if (buf[0] != '\0') {
            snprintf(out, size, "%s", buf);
        }
    }
    fclose(f);
}

static int write_fan_mode(int mode) {
    FILE *f = fopen(FAN_MODE_PATH, "w");
    if (!f) return -1;
    int rc = (fprintf(f, "%d\n", mode) > 0) ? 0 : -1;
    if (fclose(f) != 0) rc = -1;
    return rc;
}

static void write_status(const char *policy, int applied_fan, long freq_khz, long temp_mc) {
    FILE *f = fopen(STATUS_FILE, "w");
    if (!f) return;
    fprintf(f, "policy=%s\nfan_mode=%d\nmax_freq_mhz=%ld\ntemp_c=%.1f\n",
            policy, applied_fan, freq_khz / 1000L, (double)temp_mc / 1000.0);
    fclose(f);
}

int main(void) {
    signal(SIGTERM, handle_signal);
    signal(SIGINT, handle_signal);

    openlog("lenovo-fan-guard", LOG_PID, LOG_DAEMON);
    syslog(LOG_INFO, "Iniciado (dispara fan_mode=4 em >=2.5 GHz ou >=74C; volta a fan_mode=1 apos %ds frio)",
           COOLDOWN_SECS);

    int current_fan = -1;
    int cool_elapsed = 0;

    while (!g_stop) {
        char policy[32];
        read_user_mode(policy, sizeof(policy));

        long max_khz = get_max_cpu_freq_khz();
        long temp_mc = get_pkg_temp_mc();
        int desired_fan = current_fan < 0 ? 1 : current_fan;

        if (strcmp(policy, "forte") == 0) {
            desired_fan = 4;
            cool_elapsed = 0;
        } else if (strcmp(policy, "padrao") == 0) {
            desired_fan = 1;
            cool_elapsed = 0;
        } else if (strcmp(policy, "silencioso") == 0) {
            desired_fan = 0;
            cool_elapsed = 0;
        } else {
            /* Modo automatico */
            if (max_khz >= HIGH_FREQ_KHZ || temp_mc >= HIGH_TEMP_MC) {
                desired_fan = 4;
                cool_elapsed = 0;
            } else if (current_fan == 4) {
                if (max_khz < LOW_FREQ_KHZ && temp_mc < LOW_TEMP_MC) {
                    cool_elapsed += POLL_SECS;
                    if (cool_elapsed >= COOLDOWN_SECS) {
                        desired_fan = 1;
                        cool_elapsed = 0;
                    }
                } else {
                    cool_elapsed = 0;
                }
            } else {
                desired_fan = 1;
                cool_elapsed = 0;
            }
        }

        if (desired_fan != current_fan) {
            if (write_fan_mode(desired_fan) == 0) {
                syslog(LOG_INFO, "fan_mode=%d (policy=%s, max_freq=%ld MHz, temp=%.1f C)",
                       desired_fan, policy, max_khz / 1000L, (double)temp_mc / 1000.0);
                current_fan = desired_fan;
            }
        }

        write_status(policy, current_fan, max_khz, temp_mc);
        sleep(POLL_SECS);
    }

    /* Ao encerrar, devolve o controle para o modo padrao da Lenovo */
    write_fan_mode(1);
    syslog(LOG_INFO, "Encerrado; fan_mode restaurado para 1 (padrao)");
    closelog();
    return 0;
}
