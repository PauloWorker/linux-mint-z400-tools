/*
 * monitor-recursos — Monitor de recursos ultra-leve em C11 + ncursesw para Linux.
 * Le diretamente /proc e /sys (zero subprocessos no loop: < 0.5% CPU, ~2-3 MB RAM).
 *
 * Monitora: CPU (total, por nucleo, clock, temperatura), RAM & Swap,
 *           Discos & I/O em tempo real, GPUs (DRM/hwmon), Bateria e Top Processos.
 */

#ifndef _POSIX_C_SOURCE
#define _POSIX_C_SOURCE 200809L
#endif
#ifndef _DEFAULT_SOURCE
#define _DEFAULT_SOURCE
#endif

#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <locale.h>
#include <math.h>
#include <ncurses.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/utsname.h>
#include <time.h>
#include <unistd.h>

#define MAX_CORES  64
#define MAX_DISKS  16
#define MAX_IO     32
#define MAX_GPUS   8
#define MAX_PROCS  1024

typedef struct {
    unsigned long long user, nice, sys, idle, iowait, irq, softirq, steal;
} CpuTicks;

typedef struct {
    int ncores;
    double total_pct;
    double core_pct[MAX_CORES];
    double freq_cur_mhz;
    double freq_max_mhz;
    double temp_c;
    bool has_temp;
    CpuTicks prev_total;
    CpuTicks prev_cores[MAX_CORES];
    bool initialized;
} CpuStats;

typedef struct {
    double total_kb;
    double avail_kb;
    double used_kb;
    double cached_kb;
    double buffers_kb;
    double swap_total_kb;
    double swap_used_kb;
    double ram_pct;
    double swap_pct;
} MemStats;

typedef struct {
    char device[64];
    char mountpoint[128];
    char fstype[32];
    double total_bytes;
    double used_bytes;
    double pct;
} DiskPart;

typedef struct {
    char name[32];
    unsigned long long sectors_read;
    unsigned long long sectors_written;
} DiskIoSample;

typedef struct {
    DiskPart parts[MAX_DISKS];
    int nparts;
    DiskIoSample prev_io[MAX_IO];
    int nprev_io;
    double prev_time;
    double read_bps;
    double write_bps;
} DiskStats;

typedef struct {
    char card[16];
    char name[96];
    char driver[32];
    char pci_slot[32];
    char power_state[16];
    bool suspended;
    int busy_pct;       /* -1 se indisponivel */
    int clock_cur_mhz;  /* -1 se indisponivel */
    int clock_max_mhz;  /* -1 se indisponivel */
    double vram_used_mb;
    double vram_total_mb;
    double temp_c;
    bool has_temp;
} GpuInfo;

typedef struct {
    int pid;
    char name[48];
    unsigned long long utime_stime;
    double cpu_pct;
    unsigned long long rss_kb;
    double ram_pct;
} ProcInfo;

typedef struct {
    int pid;
    unsigned long long ticks;
} PrevProc;

typedef struct {
    char hostname[64];
    char kernel[64];
    long uptime_s;
    double load1, load5, load15;
    int bat_pct;
    char bat_status[24];
    double bat_watts;
    bool has_bat;
} SysHeader;

static volatile sig_atomic_t g_stop = 0;

static void handle_sig(int sig) {
    (void)sig;
    g_stop = 1;
}

static double monotonic_sec(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec / 1e9;
}

static bool read_line_trimmed(const char *path, char *buf, size_t size) {
    FILE *f = fopen(path, "r");
    if (!f) return false;
    bool ok = (fgets(buf, (int)size, f) != NULL);
    fclose(f);
    if (!ok) return false;
    size_t len = strlen(buf);
    while (len > 0 && (buf[len - 1] == '\n' || buf[len - 1] == '\r' || buf[len - 1] == ' ')) {
        buf[--len] = '\0';
    }
    return true;
}

static bool read_long_val(const char *path, long *out) {
    char buf[64];
    if (!read_line_trimmed(path, buf, sizeof(buf))) return false;
    char *end = NULL;
    errno = 0;
    long v = strtol(buf, &end, 10);
    if (errno != 0 || end == buf) return false;
    *out = v;
    return true;
}

static void format_bytes(double bytes, char *out, size_t sz) {
    const char *units[] = {"B", "KiB", "MiB", "GiB", "TiB"};
    int u = 0;
    if (bytes < 0) bytes = 0;
    while (bytes >= 1024.0 && u < 4) {
        bytes /= 1024.0;
        u++;
    }
    if (u == 0) snprintf(out, sz, "%.0f B", bytes);
    else snprintf(out, sz, "%.1f %s", bytes, units[u]);
}

static void format_rate(double bps, char *out, size_t sz) {
    char tmp[32];
    format_bytes(bps, tmp, sizeof(tmp));
    snprintf(out, sz, "%s/s", tmp);
}

static void format_uptime(long sec, char *out, size_t sz) {
    if (sec < 0) sec = 0;
    long d = sec / 86400;
    long h = (sec % 86400) / 3600;
    long m = (sec % 3600) / 60;
    long s = sec % 60;
    if (d > 0) snprintf(out, sz, "%ldd %ldh %02ldm", d, h, m);
    else if (h > 0) snprintf(out, sz, "%ldh %02ldm %02lds", h, m, s);
    else snprintf(out, sz, "%02ldm %02lds", m, s);
}

/* ==================== Coleta de Metricas ==================== */

static void collect_header(SysHeader *hdr) {
    struct utsname u;
    if (uname(&u) == 0) {
        snprintf(hdr->hostname, sizeof(hdr->hostname), "%s", u.nodename);
        snprintf(hdr->kernel, sizeof(hdr->kernel), "%s", u.release);
    }
    FILE *f = fopen("/proc/uptime", "r");
    if (f) {
        double up = 0;
        if (fscanf(f, "%lf", &up) == 1) hdr->uptime_s = (long)up;
        fclose(f);
    }
    f = fopen("/proc/loadavg", "r");
    if (f) {
        if (fscanf(f, "%lf %lf %lf", &hdr->load1, &hdr->load5, &hdr->load15) != 3) {
            hdr->load1 = hdr->load5 = hdr->load15 = 0.0;
        }
        fclose(f);
    }

    hdr->has_bat = false;
    hdr->bat_pct = 0;
    hdr->bat_watts = 0.0;
    hdr->bat_status[0] = '\0';
    const char *bats[] = {"/sys/class/power_supply/BAT1", "/sys/class/power_supply/BAT0"};
    for (int i = 0; i < 2; i++) {
        char p[128];
        long cap = 0;
        snprintf(p, sizeof(p), "%s/capacity", bats[i]);
        if (read_long_val(p, &cap)) {
            hdr->has_bat = true;
            hdr->bat_pct = (int)cap;
            snprintf(p, sizeof(p), "%s/status", bats[i]);
            read_line_trimmed(p, hdr->bat_status, sizeof(hdr->bat_status));
            long uw = 0;
            snprintf(p, sizeof(p), "%s/power_now", bats[i]);
            if (read_long_val(p, &uw) && uw > 0 && uw < 200000000L) {
                hdr->bat_watts = (double)uw / 1e6;
            }
            break;
        }
    }
}

static double calc_cpu_delta(const CpuTicks *prev, const CpuTicks *cur) {
    unsigned long long prev_idle = prev->idle + prev->iowait;
    unsigned long long cur_idle = cur->idle + cur->iowait;
    unsigned long long prev_non = prev->user + prev->nice + prev->sys + prev->irq + prev->softirq + prev->steal;
    unsigned long long cur_non = cur->user + cur->nice + cur->sys + cur->irq + cur->softirq + cur->steal;
    unsigned long long prev_tot = prev_idle + prev_non;
    unsigned long long cur_tot = cur_idle + cur_non;
    unsigned long long dt = (cur_tot > prev_tot) ? (cur_tot - prev_tot) : 0;
    unsigned long long di = (cur_idle > prev_idle) ? (cur_idle - prev_idle) : 0;
    if (dt == 0) return 0.0;
    double pct = (double)(dt - di) * 100.0 / (double)dt;
    if (pct < 0.0) pct = 0.0;
    if (pct > 100.0) pct = 100.0;
    return pct;
}

static void collect_cpu(CpuStats *cpu) {
    FILE *f = fopen("/proc/stat", "r");
    if (!f) return;

    char line[256];
    int core_idx = 0;
    CpuTicks cur_total = {0};
    CpuTicks cur_cores[MAX_CORES];
    memset(cur_cores, 0, sizeof(cur_cores));

    while (fgets(line, sizeof(line), f)) {
        if (strncmp(line, "cpu ", 4) == 0) {
            sscanf(line + 4, "%llu %llu %llu %llu %llu %llu %llu %llu",
                   &cur_total.user, &cur_total.nice, &cur_total.sys, &cur_total.idle,
                   &cur_total.iowait, &cur_total.irq, &cur_total.softirq, &cur_total.steal);
        } else if (strncmp(line, "cpu", 3) == 0 && isdigit((unsigned char)line[3])) {
            if (core_idx < MAX_CORES) {
                char *sp = strchr(line, ' ');
                if (sp) {
                    sscanf(sp + 1, "%llu %llu %llu %llu %llu %llu %llu %llu",
                           &cur_cores[core_idx].user, &cur_cores[core_idx].nice,
                           &cur_cores[core_idx].sys, &cur_cores[core_idx].idle,
                           &cur_cores[core_idx].iowait, &cur_cores[core_idx].irq,
                           &cur_cores[core_idx].softirq, &cur_cores[core_idx].steal);
                    core_idx++;
                }
            }
        } else if (strncmp(line, "intr", 4) == 0) {
            break;
        }
    }
    fclose(f);

    cpu->ncores = core_idx;
    if (cpu->initialized) {
        cpu->total_pct = calc_cpu_delta(&cpu->prev_total, &cur_total);
        for (int i = 0; i < core_idx; i++) {
            cpu->core_pct[i] = calc_cpu_delta(&cpu->prev_cores[i], &cur_cores[i]);
        }
    }
    cpu->prev_total = cur_total;
    for (int i = 0; i < core_idx; i++) {
        cpu->prev_cores[i] = cur_cores[i];
    }
    cpu->initialized = true;

    /* Frequencia media atual e maxima */
    double sum_khz = 0.0;
    int freq_n = 0;
    long max_khz = 0;
    for (int i = 0; i < core_idx; i++) {
        char p[128];
        long khz = 0;
        snprintf(p, sizeof(p), "/sys/devices/system/cpu/cpu%d/cpufreq/scaling_cur_freq", i);
        if (read_long_val(p, &khz)) {
            sum_khz += (double)khz;
            freq_n++;
        }
        if (i == 0) {
            snprintf(p, sizeof(p), "/sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq");
            read_long_val(p, &max_khz);
        }
    }
    cpu->freq_cur_mhz = (freq_n > 0) ? (sum_khz / freq_n / 1000.0) : 0.0;
    cpu->freq_max_mhz = (max_khz > 0) ? ((double)max_khz / 1000.0) : 0.0;

    /* Temperatura CPU (coretemp / k10temp / x86_pkg_temp) */
    cpu->has_temp = false;
    DIR *d = opendir("/sys/class/hwmon");
    if (d) {
        struct dirent *ent;
        while ((ent = readdir(d)) != NULL) {
            if (strncmp(ent->d_name, "hwmon", 5) != 0) continue;
            char p[256], name[64];
            snprintf(p, sizeof(p), "/sys/class/hwmon/%s/name", ent->d_name);
            if (!read_line_trimmed(p, name, sizeof(name))) continue;
            if (strcmp(name, "coretemp") == 0 || strcmp(name, "k10temp") == 0 ||
                strcmp(name, "zenpower") == 0 || strcmp(name, "cpu_thermal") == 0) {
                long mc = 0;
                snprintf(p, sizeof(p), "/sys/class/hwmon/%s/temp1_input", ent->d_name);
                if (read_long_val(p, &mc)) {
                    cpu->temp_c = (double)mc / 1000.0;
                    cpu->has_temp = true;
                    break;
                }
            }
        }
        closedir(d);
    }
}

static void collect_mem(MemStats *mem) {
    memset(mem, 0, sizeof(*mem));
    FILE *f = fopen("/proc/meminfo", "r");
    if (!f) return;
    char line[128];
    double swap_free_kb = 0.0, sreclaim = 0.0;
    while (fgets(line, sizeof(line), f)) {
        unsigned long long val = 0;
        if (sscanf(line, "MemTotal: %llu kB", &val) == 1) mem->total_kb = (double)val;
        else if (sscanf(line, "MemAvailable: %llu kB", &val) == 1) mem->avail_kb = (double)val;
        else if (sscanf(line, "Buffers: %llu kB", &val) == 1) mem->buffers_kb = (double)val;
        else if (sscanf(line, "Cached: %llu kB", &val) == 1) mem->cached_kb = (double)val;
        else if (sscanf(line, "SReclaimable: %llu kB", &val) == 1) sreclaim = (double)val;
        else if (sscanf(line, "SwapTotal: %llu kB", &val) == 1) mem->swap_total_kb = (double)val;
        else if (sscanf(line, "SwapFree: %llu kB", &val) == 1) swap_free_kb = (double)val;
    }
    fclose(f);
    mem->cached_kb += sreclaim;
    mem->used_kb = (mem->total_kb > mem->avail_kb) ? (mem->total_kb - mem->avail_kb) : 0.0;
    mem->ram_pct = (mem->total_kb > 0) ? (mem->used_kb * 100.0 / mem->total_kb) : 0.0;
    mem->swap_used_kb = (mem->swap_total_kb > swap_free_kb) ? (mem->swap_total_kb - swap_free_kb) : 0.0;
    mem->swap_pct = (mem->swap_total_kb > 0) ? (mem->swap_used_kb * 100.0 / mem->swap_total_kb) : 0.0;
}

static bool is_physical_disk_name(const char *name) {
    if (strncmp(name, "loop", 4) == 0 || strncmp(name, "ram", 3) == 0 ||
        strncmp(name, "zram", 4) == 0 || strncmp(name, "dm-", 3) == 0 ||
        strncmp(name, "sr", 2) == 0) {
        return false;
    }
    /* Exclui particoes (ex: sda1, sdb2, nvme0n1p1) mantendo o disco inteiro */
    size_t len = strlen(name);
    if (strncmp(name, "nvme", 4) == 0 || strncmp(name, "mmcblk", 6) == 0) {
        const char *p = strrchr(name, 'p');
        if (p && isdigit((unsigned char)p[1])) return false;
        return true;
    }
    if (len >= 3 && (name[0] == 's' || name[0] == 'v' || name[0] == 'h') && name[1] == 'd') {
        if (isdigit((unsigned char)name[len - 1])) return false;
        return true;
    }
    return false;
}

static void collect_disks(DiskStats *ds) {
    /* Particoes montadas deduplicadas por dispositivo /dev/ */
    ds->nparts = 0;
    FILE *f = fopen("/proc/mounts", "r");
    if (f) {
        char dev[128], mp[256], fs[64], opts[256];
        while (fscanf(f, "%127s %255s %63s %255s %*d %*d\n", dev, mp, fs, opts) == 4) {
            if (strncmp(dev, "/dev/", 5) != 0) continue;
            if (strcmp(fs, "squashfs") == 0 || strcmp(fs, "tmpfs") == 0 ||
                strcmp(fs, "devtmpfs") == 0 || strcmp(fs, "vfat") == 0) {
                /* Ignora /boot/efi vfat pequeno para foco em dados */
                if (strcmp(mp, "/boot/efi") == 0 || strcmp(fs, "vfat") != 0) continue;
            }
            if (strncmp(mp, "/snap", 5) == 0) continue;

            const char *short_dev = dev + 5;
            int existing = -1;
            for (int i = 0; i < ds->nparts; i++) {
                if (strcmp(ds->parts[i].device, short_dev) == 0) {
                    existing = i;
                    break;
                }
            }

            if (existing >= 0) {
                /* Prefere '/' ou o caminho mais curto */
                if (strcmp(mp, "/") == 0 ||
                    (strcmp(ds->parts[existing].mountpoint, "/") != 0 &&
                     strlen(mp) < strlen(ds->parts[existing].mountpoint))) {
                    snprintf(ds->parts[existing].mountpoint, sizeof(ds->parts[existing].mountpoint), "%s", mp);
                }
                continue;
            }

            if (ds->nparts >= MAX_DISKS) continue;
            struct statvfs st;
            if (statvfs(mp, &st) != 0 || st.f_blocks == 0) continue;

            DiskPart *p = &ds->parts[ds->nparts++];
            snprintf(p->device, sizeof(p->device), "%s", short_dev);
            snprintf(p->mountpoint, sizeof(p->mountpoint), "%s", mp);
            snprintf(p->fstype, sizeof(p->fstype), "%s", fs);
            p->total_bytes = (double)st.f_blocks * (double)st.f_frsize;
            double free_bytes = (double)st.f_bfree * (double)st.f_frsize;
            double avail_bytes = (double)st.f_bavail * (double)st.f_frsize;
            p->used_bytes = p->total_bytes - free_bytes;
            double denom = p->used_bytes + avail_bytes;
            p->pct = (denom > 0.0) ? (p->used_bytes * 100.0 / denom) : 0.0;
        }
        fclose(f);
    }

    /* Taxa de leitura/escrita em tempo real (/proc/diskstats) */
    double now = monotonic_sec();
    double elapsed = (ds->prev_time > 0.0) ? (now - ds->prev_time) : 0.0;
    if (elapsed < 0.05) elapsed = 0.05;

    DiskIoSample cur_io[MAX_IO];
    int ncur = 0;
    double r_bps = 0.0, w_bps = 0.0;

    f = fopen("/proc/diskstats", "r");
    if (f) {
        char line[256];
        while (fgets(line, sizeof(line), f)) {
            char name[32];
            unsigned long long rd_ios, rd_m, rd_sec, rd_t, wr_ios, wr_m, wr_sec;
            if (sscanf(line, " %*u %*u %31s %llu %llu %llu %llu %llu %llu %llu",
                       name, &rd_ios, &rd_m, &rd_sec, &rd_t, &wr_ios, &wr_m, &wr_sec) == 8) {
                if (!is_physical_disk_name(name) || ncur >= MAX_IO) continue;
                snprintf(cur_io[ncur].name, sizeof(cur_io[ncur].name), "%s", name);
                cur_io[ncur].sectors_read = rd_sec;
                cur_io[ncur].sectors_written = wr_sec;

                if (ds->prev_time > 0.0) {
                    for (int j = 0; j < ds->nprev_io; j++) {
                        if (strcmp(ds->prev_io[j].name, name) == 0) {
                            if (rd_sec >= ds->prev_io[j].sectors_read)
                                r_bps += (double)(rd_sec - ds->prev_io[j].sectors_read) * 512.0 / elapsed;
                            if (wr_sec >= ds->prev_io[j].sectors_written)
                                w_bps += (double)(wr_sec - ds->prev_io[j].sectors_written) * 512.0 / elapsed;
                            break;
                        }
                    }
                }
                ncur++;
            }
        }
        fclose(f);
    }

    memcpy(ds->prev_io, cur_io, (size_t)ncur * sizeof(DiskIoSample));
    ds->nprev_io = ncur;
    ds->prev_time = now;
    ds->read_bps = r_bps;
    ds->write_bps = w_bps;
}

static void resolve_gpu_name(const char *vendor_hex, const char *dev_hex, char *out, size_t sz) {
    if (strcasecmp(vendor_hex, "0x8086") == 0) {
        if (strcasecmp(dev_hex, "0x0166") == 0)
            snprintf(out, sz, "Intel HD Graphics 4000 (Ivy Bridge)");
        else
            snprintf(out, sz, "Intel Graphics (%s)", dev_hex);
    } else if (strcasecmp(vendor_hex, "0x10de") == 0) {
        if (strcasecmp(dev_hex, "0x0de3") == 0)
            snprintf(out, sz, "NVIDIA GeForce GT 635M (GF108M)");
        else
            snprintf(out, sz, "NVIDIA GPU (%s)", dev_hex);
    } else if (strcasecmp(vendor_hex, "0x1002") == 0 || strcasecmp(vendor_hex, "0x1022") == 0) {
        snprintf(out, sz, "AMD Radeon GPU (%s)", dev_hex);
    } else {
        snprintf(out, sz, "GPU %s:%s", vendor_hex, dev_hex);
    }
}

static int collect_gpus(GpuInfo *gpus, int max_gpus) {
    int count = 0;
    DIR *d = opendir("/sys/class/drm");
    if (!d) return 0;

    struct dirent *ent;
    while ((ent = readdir(d)) != NULL && count < max_gpus) {
        if (strncmp(ent->d_name, "card", 4) != 0) continue;
        if (!isdigit((unsigned char)ent->d_name[4]) || strchr(ent->d_name, '-') != NULL) continue;

        char dev_dir[256];
        snprintf(dev_dir, sizeof(dev_dir), "/sys/class/drm/%s/device", ent->d_name);
        struct stat st;
        if (stat(dev_dir, &st) != 0) continue;

        GpuInfo *g = &gpus[count];
        memset(g, 0, sizeof(*g));
        g->busy_pct = -1;
        g->clock_cur_mhz = -1;
        g->clock_max_mhz = -1;
        snprintf(g->card, sizeof(g->card), "%s", ent->d_name);

        char p[320], vendor[32] = "", devid[32] = "";
        snprintf(p, sizeof(p), "%s/vendor", dev_dir);
        read_line_trimmed(p, vendor, sizeof(vendor));
        snprintf(p, sizeof(p), "%s/device", dev_dir);
        read_line_trimmed(p, devid, sizeof(devid));
        resolve_gpu_name(vendor, devid, g->name, sizeof(g->name));

        snprintf(p, sizeof(p), "%s/uevent", dev_dir);
        FILE *uf = fopen(p, "r");
        if (uf) {
            char line[160];
            while (fgets(line, sizeof(line), uf)) {
                if (strncmp(line, "DRIVER=", 7) == 0) {
                    snprintf(g->driver, sizeof(g->driver), "%s", line + 7);
                    g->driver[strcspn(g->driver, "\r\n")] = '\0';
                } else if (strncmp(line, "PCI_SLOT_NAME=", 14) == 0) {
                    snprintf(g->pci_slot, sizeof(g->pci_slot), "%s", line + 14);
                    g->pci_slot[strcspn(g->pci_slot, "\r\n")] = '\0';
                }
            }
            fclose(uf);
        }

        snprintf(p, sizeof(p), "%s/power_state", dev_dir);
        read_line_trimmed(p, g->power_state, sizeof(g->power_state));
        g->suspended = (strncasecmp(g->power_state, "D3", 2) == 0);

        if (!g->suspended) {
            long val = 0;
            snprintf(p, sizeof(p), "%s/gpu_busy_percent", dev_dir);
            if (read_long_val(p, &val)) g->busy_pct = (int)val;

            snprintf(p, sizeof(p), "/sys/class/drm/%s/gt_cur_freq_mhz", ent->d_name);
            if (read_long_val(p, &val)) g->clock_cur_mhz = (int)val;
            snprintf(p, sizeof(p), "/sys/class/drm/%s/gt_max_freq_mhz", ent->d_name);
            if (read_long_val(p, &val)) g->clock_max_mhz = (int)val;

            long vu = 0, vt = 0;
            snprintf(p, sizeof(p), "%s/mem_info_vram_used", dev_dir);
            if (read_long_val(p, &vu)) {
                snprintf(p, sizeof(p), "%s/mem_info_vram_total", dev_dir);
                if (read_long_val(p, &vt) && vt > 0) {
                    g->vram_used_mb = (double)vu / (1024.0 * 1024.0);
                    g->vram_total_mb = (double)vt / (1024.0 * 1024.0);
                }
            }

            char hw_dir[320];
            snprintf(hw_dir, sizeof(hw_dir), "%s/hwmon", dev_dir);
            DIR *hd = opendir(hw_dir);
            if (hd) {
                struct dirent *he;
                while ((he = readdir(hd)) != NULL) {
                    if (strncmp(he->d_name, "hwmon", 5) != 0) continue;
                    snprintf(p, sizeof(p), "%s/%s/temp1_input", hw_dir, he->d_name);
                    if (read_long_val(p, &val)) {
                        g->temp_c = (double)val / 1000.0;
                        g->has_temp = true;
                        break;
                    }
                }
                closedir(hd);
            }
        }
        count++;
    }
    closedir(d);

    /* Ordena para manter Intel (00:02.0) sempre como GPU 0 e NVIDIA (01:00.0) como GPU 1 */
    for (int i = 0; i < count - 1; i++) {
        for (int j = i + 1; j < count; j++) {
            if (strcmp(gpus[j].pci_slot, gpus[i].pci_slot) < 0) {
                GpuInfo tmp = gpus[i];
                gpus[i] = gpus[j];
                gpus[j] = tmp;
            }
        }
    }
    return count;
}

static bool g_sort_by_ram = false;

static int cmp_proc(const void *a, const void *b) {
    const ProcInfo *pa = (const ProcInfo *)a;
    const ProcInfo *pb = (const ProcInfo *)b;
    if (g_sort_by_ram) {
        if (pb->rss_kb != pa->rss_kb) return (pb->rss_kb > pa->rss_kb) ? 1 : -1;
        return (pb->cpu_pct > pa->cpu_pct) ? 1 : -1;
    }
    if (pb->cpu_pct != pa->cpu_pct) return (pb->cpu_pct > pa->cpu_pct) ? 1 : -1;
    return (pb->rss_kb > pa->rss_kb) ? 1 : -1;
}

static int collect_procs(
    ProcInfo *out,
    int max_out,
    PrevProc *prev_list,
    int *nprev,
    double *prev_time,
    double total_ram_kb) {
    double now = monotonic_sec();
    double elapsed = (*prev_time > 0.0) ? (now - *prev_time) : 0.0;
    long clk_tck = sysconf(_SC_CLK_TCK);
    if (clk_tck <= 0) clk_tck = 100;
    long page_kb = sysconf(_SC_PAGESIZE) / 1024;
    if (page_kb <= 0) page_kb = 4;

    DIR *d = opendir("/proc");
    if (!d) return 0;

    static PrevProc new_prev[MAX_PROCS];
    int n_new_prev = 0;
    int count = 0;

    struct dirent *ent;
    while ((ent = readdir(d)) != NULL && count < max_out) {
        if (!isdigit((unsigned char)ent->d_name[0])) continue;
        int pid = atoi(ent->d_name);
        if (pid <= 0) continue;

        char p[96], buf[512];
        snprintf(p, sizeof(p), "/proc/%d/stat", pid);
        FILE *f = fopen(p, "r");
        if (!f) continue;
        bool ok = (fgets(buf, sizeof(buf), f) != NULL);
        fclose(f);
        if (!ok) continue;

        char *lp = strchr(buf, '(');
        char *rp = strrchr(buf, ')');
        if (!lp || !rp || rp <= lp) continue;

        ProcInfo *pi = &out[count];
        memset(pi, 0, sizeof(*pi));
        pi->pid = pid;
        size_t nlen = (size_t)(rp - lp - 1);
        if (nlen >= sizeof(pi->name)) nlen = sizeof(pi->name) - 1;
        memcpy(pi->name, lp + 1, nlen);
        pi->name[nlen] = '\0';

        unsigned long long utime = 0, stime = 0;
        long rss_pages = 0;
        /* Campos apos ") ": state(3) ppid(4) pgrp(5) sess(6) tty(7) tpgid(8) flags(9)
         * minflt(10) cminflt(11) majflt(12) cmajflt(13) utime(14) stime(15)
         * cutime(16) cstime(17) prio(18) nice(19) nthreads(20) itreal(21) starttime(22) vsize(23) rss(24) */
        if (sscanf(rp + 2,
                   "%*c %*d %*d %*d %*d %*d %*u %*u %*u %*u %*u %llu %llu %*d %*d %*d %*d %*d %*d %*u %*u %ld",
                   &utime, &stime, &rss_pages) < 3) {
            continue;
        }

        unsigned long long ticks = utime + stime;
        pi->utime_stime = ticks;
        pi->rss_kb = (rss_pages > 0) ? ((unsigned long long)rss_pages * (unsigned long long)page_kb) : 0;
        pi->ram_pct = (total_ram_kb > 0.0) ? ((double)pi->rss_kb * 100.0 / total_ram_kb) : 0.0;

        if (elapsed >= 0.05) {
            for (int j = 0; j < *nprev; j++) {
                if (prev_list[j].pid == pid) {
                    if (ticks >= prev_list[j].ticks) {
                        pi->cpu_pct = (double)(ticks - prev_list[j].ticks) * 100.0 / ((double)clk_tck * elapsed);
                    }
                    break;
                }
            }
        }

        if (n_new_prev < MAX_PROCS) {
            new_prev[n_new_prev].pid = pid;
            new_prev[n_new_prev].ticks = ticks;
            n_new_prev++;
        }
        count++;
    }
    closedir(d);

    memcpy(prev_list, new_prev, (size_t)n_new_prev * sizeof(PrevProc));
    *nprev = n_new_prev;
    *prev_time = now;

    qsort(out, (size_t)count, sizeof(ProcInfo), cmp_proc);
    return count;
}

/* ==================== Renderizacao ncursesw ==================== */

enum {
    CP_CYAN = 1,
    CP_GREEN,
    CP_YELLOW,
    CP_RED,
    CP_MAGENTA,
    CP_BLUE,
    CP_DIM,
    CP_HEADER_LIVE,
    CP_HEADER_PAUSE
};

static int color_for_pct(double pct) {
    if (pct >= 85.0) return CP_RED;
    if (pct >= 65.0) return CP_YELLOW;
    if (pct >= 40.0) return CP_CYAN;
    return CP_GREEN;
}

static int color_for_temp(double c) {
    if (c >= 80.0) return CP_RED;
    if (c >= 70.0) return CP_YELLOW;
    return CP_GREEN;
}

static void draw_box_titled(int y, int x, int h, int w, const char *title, int color_pair) {
    if (h < 3 || w < 10) return;
    attron(COLOR_PAIR(color_pair));
    mvaddch(y, x, ACS_ULCORNER);
    mvhline(y, x + 1, ACS_HLINE, w - 2);
    mvaddch(y, x + w - 1, ACS_URCORNER);
    mvvline(y + 1, x, ACS_VLINE, h - 2);
    mvvline(y + 1, x + w - 1, ACS_VLINE, h - 2);
    mvaddch(y + h - 1, x, ACS_LLCORNER);
    mvhline(y + h - 1, x + 1, ACS_HLINE, w - 2);
    mvaddch(y + h - 1, x + w - 1, ACS_LRCORNER);
    if (title && title[0]) {
        attron(A_BOLD);
        mvprintw(y, x + 2, " %s ", title);
        attroff(A_BOLD);
    }
    attroff(COLOR_PAIR(color_pair));
}

static void draw_bar(int y, int x, int width, double pct, int force_color) {
    if (width < 4) return;
    if (pct < 0.0) pct = 0.0;
    if (pct > 100.0) pct = 100.0;
    int filled = (int)llround((pct / 100.0) * width);
    if (filled > width) filled = width;
    int cp = force_color > 0 ? force_color : color_for_pct(pct);

    move(y, x);
    attron(COLOR_PAIR(cp));
    for (int i = 0; i < filled; i++) addstr("█");
    attroff(COLOR_PAIR(cp));
    attron(COLOR_PAIR(CP_DIM));
    for (int i = filled; i < width; i++) addstr("░");
    attroff(COLOR_PAIR(CP_DIM));
}

static void render_tui(
    const SysHeader *hdr,
    const CpuStats *cpu,
    const MemStats *mem,
    const DiskStats *ds,
    const GpuInfo *gpus,
    int ngpus,
    const ProcInfo *procs,
    int nprocs,
    double interval,
    bool paused,
    bool show_procs) {
    int rows, cols;
    getmaxyx(stdscr, rows, cols);
    erase();

    if (cols < 60 || rows < 16) {
        mvprintw(0, 0, "Terminal muito pequeno (%dx%d). Aumente a janela.", cols, rows);
        refresh();
        return;
    }

    /* 1. Cabecalho (3 linhas) */
    draw_box_titled(0, 0, 3, cols, "Monitor de Recursos Linux (C Nativo)", CP_CYAN);
    char up_str[32], clk_str[16];
    format_uptime(hdr->uptime_s, up_str, sizeof(up_str));
    time_t now_t = time(NULL);
    struct tm tm_now;
    localtime_r(&now_t, &tm_now);
    strftime(clk_str, sizeof(clk_str), "%H:%M:%S", &tm_now);

    attron(A_BOLD);
    mvprintw(1, 2, "%s", hdr->hostname);
    attroff(A_BOLD);
    attron(COLOR_PAIR(CP_DIM));
    printw(" (%s)", hdr->kernel);
    attroff(COLOR_PAIR(CP_DIM));

    char right_buf[160];
    if (hdr->has_bat) {
        if (hdr->bat_watts > 0.1) {
            snprintf(right_buf, sizeof(right_buf), "Bat:%d%%(%.1fW) | Up:%s | Load:%.2f %.2f | %s (%.1fs)",
                     hdr->bat_pct, hdr->bat_watts, up_str, hdr->load1, hdr->load5, clk_str, interval);
        } else {
            snprintf(right_buf, sizeof(right_buf), "Bat:%d%%(%s) | Up:%s | Load:%.2f %.2f | %s (%.1fs)",
                     hdr->bat_pct, hdr->bat_status, up_str, hdr->load1, hdr->load5, clk_str, interval);
        }
    } else {
        snprintf(right_buf, sizeof(right_buf), "Up:%s | Load:%.2f %.2f | %s (%.1fs)",
                 up_str, hdr->load1, hdr->load5, clk_str, interval);
    }

    int badge_len = paused ? 9 : 9;
    int rx = cols - (int)strlen(right_buf) - badge_len - 3;
    if (rx > 28) {
        mvprintw(1, rx, "%s ", right_buf);
    }
    attron(COLOR_PAIR(paused ? CP_HEADER_PAUSE : CP_HEADER_LIVE) | A_BOLD);
    mvprintw(1, cols - badge_len - 2, "%s", paused ? " PAUSADO " : " AO VIVO ");
    attroff(COLOR_PAIR(paused ? CP_HEADER_PAUSE : CP_HEADER_LIVE) | A_BOLD);

    int y = 3;
    bool two_col = (cols >= 96);
    int left_w = two_col ? (cols / 2) : cols;
    int right_x = two_col ? left_w : 0;
    int right_w = two_col ? (cols - left_w) : cols;

    /* 2. CPU & RAM */
    int core_rows = (cpu->ncores > 0) ? ((cpu->ncores + 1) / 2) : 1;
    if (core_rows > 4) core_rows = 4;
    int cpu_h = 4 + core_rows + 1;
    if (cpu_h < 7) cpu_h = 7;

    draw_box_titled(y, 0, cpu_h, left_w, "CPU", CP_CYAN);
    attron(COLOR_PAIR(color_for_pct(cpu->total_pct)) | A_BOLD);
    mvprintw(y + 1, 2, "Total: %5.1f%% ", cpu->total_pct);
    attroff(COLOR_PAIR(color_for_pct(cpu->total_pct)) | A_BOLD);
    int cpu_bar_w = left_w - 20;
    if (cpu_bar_w > 32) cpu_bar_w = 32;
    draw_bar(y + 1, 16, cpu_bar_w, cpu->total_pct, 0);

    mvprintw(y + 2, 2, "Clock: %4.0f/%.0f MHz", cpu->freq_cur_mhz, cpu->freq_max_mhz);
    if (cpu->has_temp) {
        printw("  |  Temp: ");
        attron(COLOR_PAIR(color_for_temp(cpu->temp_c)) | A_BOLD);
        printw("%.1f C", cpu->temp_c);
        attroff(COLOR_PAIR(color_for_temp(cpu->temp_c)) | A_BOLD);
    }

    int col_w = (left_w - 4) / 2;
    int c_bar_w = col_w - 14;
    if (c_bar_w < 6) c_bar_w = 6;
    if (c_bar_w > 16) c_bar_w = 16;
    for (int i = 0; i < cpu->ncores && i < core_rows * 2; i++) {
        int r = i % core_rows;
        int c = i / core_rows;
        int cx = 2 + c * col_w;
        int cy = y + 4 + r;
        mvprintw(cy, cx, "C%-2d ", i);
        draw_bar(cy, cx + 4, c_bar_w, cpu->core_pct[i], 0);
        attron(COLOR_PAIR(color_for_pct(cpu->core_pct[i])));
        mvprintw(cy, cx + 5 + c_bar_w, "%5.1f%%", cpu->core_pct[i]);
        attroff(COLOR_PAIR(color_for_pct(cpu->core_pct[i])));
    }

    /* RAM & Swap */
    int mem_y = two_col ? y : (y + cpu_h);
    int mem_h = two_col ? cpu_h : 7;
    draw_box_titled(mem_y, right_x, mem_h, right_w, "Memoria RAM & Swap", CP_MAGENTA);

    char used_s[24], tot_s[24], av_s[24], ca_s[24], bf_s[24], swu_s[24], swt_s[24];
    format_bytes(mem->used_kb * 1024.0, used_s, sizeof(used_s));
    format_bytes(mem->total_kb * 1024.0, tot_s, sizeof(tot_s));
    format_bytes(mem->avail_kb * 1024.0, av_s, sizeof(av_s));
    format_bytes(mem->cached_kb * 1024.0, ca_s, sizeof(ca_s));
    format_bytes(mem->buffers_kb * 1024.0, bf_s, sizeof(bf_s));
    format_bytes(mem->swap_used_kb * 1024.0, swu_s, sizeof(swu_s));
    format_bytes(mem->swap_total_kb * 1024.0, swt_s, sizeof(swt_s));

    attron(COLOR_PAIR(color_for_pct(mem->ram_pct)) | A_BOLD);
    mvprintw(mem_y + 1, right_x + 2, "RAM:  %5.1f%% ", mem->ram_pct);
    attroff(COLOR_PAIR(color_for_pct(mem->ram_pct)) | A_BOLD);
    int mem_bar_w = right_w - 19;
    if (mem_bar_w > 32) mem_bar_w = 32;
    draw_bar(mem_y + 1, right_x + 15, mem_bar_w, mem->ram_pct, 0);

    mvprintw(mem_y + 2, right_x + 2, "Usada: %s / %s  |  Livre: %s", used_s, tot_s, av_s);
    attron(COLOR_PAIR(CP_DIM));
    mvprintw(mem_y + 3, right_x + 2, "Cache: %s  |  Buffers: %s", ca_s, bf_s);
    attroff(COLOR_PAIR(CP_DIM));

    if (mem->swap_total_kb > 0) {
        attron(COLOR_PAIR(color_for_pct(mem->swap_pct)));
        mvprintw(mem_y + 5, right_x + 2, "Swap: %5.1f%% ", mem->swap_pct);
        attroff(COLOR_PAIR(color_for_pct(mem->swap_pct)));
        int sw_bar_w = right_w - 36;
        if (sw_bar_w < 8) sw_bar_w = 8;
        if (sw_bar_w > 22) sw_bar_w = 22;
        draw_bar(mem_y + 5, right_x + 15, sw_bar_w, mem->swap_pct, 0);
        mvprintw(mem_y + 5, right_x + 16 + sw_bar_w, "%s / %s", swu_s, swt_s);
    } else {
        mvprintw(mem_y + 5, right_x + 2, "Swap: Desativado");
    }

    y = two_col ? (y + cpu_h) : (mem_y + mem_h);

    /* 3. Discos & GPUs */
    int disk_rows = ds->nparts > 0 ? (ds->nparts > 4 ? 4 : ds->nparts) : 1;
    int gpu_rows = ngpus > 0 ? ngpus * 2 : 1;
    int mid_h = (disk_rows + 4 > gpu_rows + 3) ? (disk_rows + 4) : (gpu_rows + 3);
    if (mid_h < 7) mid_h = 7;

    draw_box_titled(y, 0, mid_h, left_w, "Discos & I/O", CP_YELLOW);
    for (int i = 0; i < ds->nparts && i < 4; i++) {
        char du[20], dt[20];
        format_bytes(ds->parts[i].used_bytes, du, sizeof(du));
        format_bytes(ds->parts[i].total_bytes, dt, sizeof(dt));
        mvprintw(y + 1 + i, 2, "%-5s %-12.12s ", ds->parts[i].device, ds->parts[i].mountpoint);
        int dbw = left_w - 42;
        if (dbw < 8) dbw = 8;
        if (dbw > 14) dbw = 14;
        draw_bar(y + 1 + i, 21, dbw, ds->parts[i].pct, 0);
        mvprintw(y + 1 + i, 22 + dbw, "%4.1f%% %s/%s", ds->parts[i].pct, du, dt);
    }

    char rd_s[24], wr_s[24];
    format_rate(ds->read_bps, rd_s, sizeof(rd_s));
    format_rate(ds->write_bps, wr_s, sizeof(wr_s));
    mvprintw(y + mid_h - 2, 2, "I/O: ");
    attron(COLOR_PAIR(CP_GREEN) | A_BOLD);
    printw("R %s", rd_s);
    attroff(COLOR_PAIR(CP_GREEN) | A_BOLD);
    printw("  |  ");
    attron(COLOR_PAIR(CP_YELLOW) | A_BOLD);
    printw("W %s", wr_s);
    attroff(COLOR_PAIR(CP_YELLOW) | A_BOLD);

    /* GPUs */
    int gpu_y = two_col ? y : (y + mid_h);
    int gpu_h = two_col ? mid_h : (gpu_rows + 3);
    if (gpu_h < 6) gpu_h = 6;
    draw_box_titled(gpu_y, right_x, gpu_h, right_w, "GPUs", CP_GREEN);

    int gy = gpu_y + 1;
    if (ngpus == 0) {
        mvprintw(gy, right_x + 2, "Nenhuma GPU detectada em /sys/class/drm");
    } else {
        for (int i = 0; i < ngpus && gy < gpu_y + gpu_h - 1; i++) {
            const GpuInfo *g = &gpus[i];
            attron(COLOR_PAIR(CP_GREEN) | A_BOLD);
            mvprintw(gy, right_x + 2, "GPU%d: ", i);
            attroff(COLOR_PAIR(CP_GREEN) | A_BOLD);
            printw("%.*s", right_w - 22, g->name);
            attron(COLOR_PAIR(CP_DIM));
            printw(" [%s]", g->driver[0] ? g->driver : "drm");
            attroff(COLOR_PAIR(CP_DIM));
            gy++;
            if (gy >= gpu_y + gpu_h - 1) break;

            if (g->suspended) {
                attron(COLOR_PAIR(CP_YELLOW));
                mvprintw(gy, right_x + 4, "Estado: Suspensa (%s) - economia de energia", g->power_state);
                attroff(COLOR_PAIR(CP_YELLOW));
            } else if (g->busy_pct >= 0) {
                mvprintw(gy, right_x + 4, "Uso: %3d%% ", g->busy_pct);
                draw_bar(gy, right_x + 14, 14, (double)g->busy_pct, 0);
                if (g->has_temp) printw("  Temp: %.1f C", g->temp_c);
            } else if (g->clock_cur_mhz >= 0 && g->clock_max_mhz > 0) {
                double fpct = (double)g->clock_cur_mhz * 100.0 / (double)g->clock_max_mhz;
                mvprintw(gy, right_x + 4, "Clock: %4d/%d MHz ", g->clock_cur_mhz, g->clock_max_mhz);
                draw_bar(gy, right_x + 24, 12, fpct, CP_CYAN);
                attron(COLOR_PAIR(CP_GREEN));
                mvprintw(gy, right_x + 37, " %s", g->power_state);
                attroff(COLOR_PAIR(CP_GREEN));
            } else {
                mvprintw(gy, right_x + 4, "Ativa (%s)", g->power_state[0] ? g->power_state : "D0");
                if (g->has_temp) {
                    printw("  |  Temp: ");
                    attron(COLOR_PAIR(color_for_temp(g->temp_c)) | A_BOLD);
                    printw("%.1f C", g->temp_c);
                    attroff(COLOR_PAIR(color_for_temp(g->temp_c)) | A_BOLD);
                }
            }
            gy++;
        }
    }

    y = two_col ? (y + mid_h) : (gpu_y + gpu_h);

    /* 4. Top Processos */
    int footer_y = rows - 1;
    if (show_procs && footer_y - y >= 5) {
        int ph = footer_y - y;
        char ptitle[64];
        snprintf(ptitle, sizeof(ptitle), "Top Processos (ordenado por %s)", g_sort_by_ram ? "RAM" : "CPU");
        draw_box_titled(y, 0, ph, cols, ptitle, CP_BLUE);

        attron(A_BOLD | COLOR_PAIR(CP_DIM));
        mvprintw(y + 1, 2, "%-7s %-26s %8s %8s %12s",
                 "PID", "PROCESSO",
                 g_sort_by_ram ? "CPU %" : "CPU % v",
                 g_sort_by_ram ? "RAM % v" : "RAM %",
                 "RAM (RSS)");
        attroff(A_BOLD | COLOR_PAIR(CP_DIM));

        int max_rows = ph - 3;
        for (int i = 0; i < nprocs && i < max_rows; i++) {
            char rss_s[20];
            format_bytes((double)procs[i].rss_kb * 1024.0, rss_s, sizeof(rss_s));
            mvprintw(y + 2 + i, 2, "%-7d %-26.26s ", procs[i].pid, procs[i].name);
            attron(COLOR_PAIR(color_for_pct(procs[i].cpu_pct > 100.0 ? 100.0 : procs[i].cpu_pct)));
            printw("%7.1f%% ", procs[i].cpu_pct);
            attroff(COLOR_PAIR(color_for_pct(procs[i].cpu_pct > 100.0 ? 100.0 : procs[i].cpu_pct)));
            attron(COLOR_PAIR(color_for_pct(procs[i].ram_pct)));
            printw("%7.1f%% ", procs[i].ram_pct);
            attroff(COLOR_PAIR(color_for_pct(procs[i].ram_pct)));
            attron(COLOR_PAIR(CP_MAGENTA));
            printw("%12s", rss_s);
            attroff(COLOR_PAIR(CP_MAGENTA));
        }
    }

    /* 5. Rodape de atalhos */
    const char *foot = "[q] Sair   [p/Espaco] Pausar   [s] Ordenar CPU/RAM   [t] Processos   [+/-] Intervalo   [r] Atualizar";
    int fx = (cols - (int)strlen(foot)) / 2;
    if (fx < 0) fx = 0;
    attron(COLOR_PAIR(CP_CYAN));
    mvprintw(footer_y, fx, "%.*s", cols, foot);
    attroff(COLOR_PAIR(CP_CYAN));

    refresh();
}

static void print_once_snapshot(
    const SysHeader *hdr,
    const CpuStats *cpu,
    const MemStats *mem,
    const DiskStats *ds,
    const GpuInfo *gpus,
    int ngpus,
    const ProcInfo *procs,
    int nprocs,
    bool show_procs) {
    char up[32], ru[20], rt[20], ra[20], su[20], st[20], rd[20], wr[20];
    format_uptime(hdr->uptime_s, up, sizeof(up));
    format_bytes(mem->used_kb * 1024.0, ru, sizeof(ru));
    format_bytes(mem->total_kb * 1024.0, rt, sizeof(rt));
    format_bytes(mem->avail_kb * 1024.0, ra, sizeof(ra));
    format_bytes(mem->swap_used_kb * 1024.0, su, sizeof(su));
    format_bytes(mem->swap_total_kb * 1024.0, st, sizeof(st));
    format_rate(ds->read_bps, rd, sizeof(rd));
    format_rate(ds->write_bps, wr, sizeof(wr));

    printf("=== Monitor de Recursos Linux (C Nativo) ===\n");
    printf("Host: %s (%s) | Uptime: %s | Load: %.2f %.2f %.2f",
           hdr->hostname, hdr->kernel, up, hdr->load1, hdr->load5, hdr->load15);
    if (hdr->has_bat) printf(" | Bateria: %d%% (%s)", hdr->bat_pct, hdr->bat_status);
    printf("\n\n");

    printf("[CPU] Total: %.1f%% | Clock: %.0f/%.0f MHz", cpu->total_pct, cpu->freq_cur_mhz, cpu->freq_max_mhz);
    if (cpu->has_temp) printf(" | Temp: %.1f C", cpu->temp_c);
    printf("\n  Nucleos:");
    for (int i = 0; i < cpu->ncores; i++) printf(" C%d=%.1f%%", i, cpu->core_pct[i]);
    printf("\n\n");

    printf("[RAM] %.1f%% (%s / %s, disponivel %s) | Swap: %.1f%% (%s / %s)\n\n",
           mem->ram_pct, ru, rt, ra, mem->swap_pct, su, st);

    printf("[DISCOS] I/O Total: R %s | W %s\n", rd, wr);
    for (int i = 0; i < ds->nparts; i++) {
        char du[20], dt[20];
        format_bytes(ds->parts[i].used_bytes, du, sizeof(du));
        format_bytes(ds->parts[i].total_bytes, dt, sizeof(dt));
        printf("  %-6s %-16s %5.1f%% (%s / %s, %s)\n",
               ds->parts[i].device, ds->parts[i].mountpoint, ds->parts[i].pct, du, dt, ds->parts[i].fstype);
    }
    printf("\n");

    printf("[GPUs]\n");
    for (int i = 0; i < ngpus; i++) {
        const GpuInfo *g = &gpus[i];
        printf("  GPU%d: %s [%s · %s] -> ", i, g->name, g->driver, g->pci_slot);
        if (g->suspended) printf("Suspensa (%s)\n", g->power_state);
        else if (g->clock_cur_mhz >= 0) printf("Clock %d/%d MHz (%s)\n", g->clock_cur_mhz, g->clock_max_mhz, g->power_state);
        else {
            printf("Ativa (%s)", g->power_state);
            if (g->has_temp) printf(" Temp %.1f C", g->temp_c);
            printf("\n");
        }
    }

    if (show_procs && nprocs > 0) {
        printf("\n[Top Processos (%s)]\n", g_sort_by_ram ? "RAM" : "CPU");
        int lim = nprocs < 6 ? nprocs : 6;
        for (int i = 0; i < lim; i++) {
            char rs[20];
            format_bytes((double)procs[i].rss_kb * 1024.0, rs, sizeof(rs));
            printf("  PID %-6d %-22.22s CPU %5.1f%% | RAM %5.1f%% (%s)\n",
                   procs[i].pid, procs[i].name, procs[i].cpu_pct, procs[i].ram_pct, rs);
        }
    }
}

int main(int argc, char **argv) {
    double interval = 1.5;
    bool once = false;
    bool show_procs = true;

    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "-h") == 0 || strcmp(argv[i], "--help") == 0) {
            printf("Uso: monitor-recursos [-i SEG] [--once] [--sort cpu|ram] [--no-procs]\n");
            printf("  -i, --interval SEG  Intervalo de atualizacao (padrao: 1.5s, min: 0.5s)\n");
            printf("  --once              Imprime um snapshot unico e encerra\n");
            printf("  --sort cpu|ram      Ordenacao inicial dos processos (padrao: cpu)\n");
            printf("  --no-procs          Oculta a tabela de processos\n");
            return 0;
        } else if ((strcmp(argv[i], "-i") == 0 || strcmp(argv[i], "--interval") == 0) && i + 1 < argc) {
            interval = atof(argv[++i]);
            if (interval < 0.5) interval = 0.5;
            if (interval > 10.0) interval = 10.0;
        } else if (strcmp(argv[i], "--once") == 0) {
            once = true;
        } else if (strcmp(argv[i], "--no-procs") == 0) {
            show_procs = false;
        } else if (strcmp(argv[i], "--sort") == 0 && i + 1 < argc) {
            g_sort_by_ram = (strcmp(argv[++i], "ram") == 0);
        }
    }

    setlocale(LC_ALL, "");
    signal(SIGINT, handle_sig);
    signal(SIGTERM, handle_sig);

    SysHeader hdr = {0};
    CpuStats cpu = {0};
    MemStats mem = {0};
    DiskStats ds = {0};
    GpuInfo gpus[MAX_GPUS];
    static ProcInfo procs[MAX_PROCS];
    static PrevProc prev_procs[MAX_PROCS];
    int nprev_procs = 0;
    double prev_proc_time = 0.0;

    /* Aquecimento dos contadores diferenciais */
    collect_cpu(&cpu);
    collect_mem(&mem);
    collect_disks(&ds);
    if (show_procs) collect_procs(procs, MAX_PROCS, prev_procs, &nprev_procs, &prev_proc_time, mem.total_kb);
    usleep(300000);

    collect_header(&hdr);
    collect_cpu(&cpu);
    collect_mem(&mem);
    collect_disks(&ds);
    int ngpus = collect_gpus(gpus, MAX_GPUS);
    int nprocs = show_procs ? collect_procs(procs, MAX_PROCS, prev_procs, &nprev_procs, &prev_proc_time, mem.total_kb) : 0;

    if (once || !isatty(STDOUT_FILENO)) {
        print_once_snapshot(&hdr, &cpu, &mem, &ds, gpus, ngpus, procs, nprocs, show_procs);
        return 0;
    }

    initscr();
    cbreak();
    noecho();
    curs_set(0);
    keypad(stdscr, TRUE);
    timeout(150);

    if (has_colors()) {
        start_color();
        use_default_colors();
        init_pair(CP_CYAN, COLOR_CYAN, -1);
        init_pair(CP_GREEN, COLOR_GREEN, -1);
        init_pair(CP_YELLOW, COLOR_YELLOW, -1);
        init_pair(CP_RED, COLOR_RED, -1);
        init_pair(CP_MAGENTA, COLOR_MAGENTA, -1);
        init_pair(CP_BLUE, COLOR_BLUE, -1);
        init_pair(CP_DIM, COLOR_WHITE, -1);
        init_pair(CP_HEADER_LIVE, COLOR_BLACK, COLOR_GREEN);
        init_pair(CP_HEADER_PAUSE, COLOR_BLACK, COLOR_YELLOW);
    }

    bool paused = false;
    double next_tick = monotonic_sec() + interval;
    render_tui(&hdr, &cpu, &mem, &ds, gpus, ngpus, procs, nprocs, interval, paused, show_procs);

    while (!g_stop) {
        int ch = getch();
        bool need_render = false;

        if (ch != ERR) {
            if (ch == 'q' || ch == 'Q') break;
            if (ch == 'p' || ch == 'P' || ch == ' ') {
                paused = !paused;
                need_render = true;
            } else if (ch == 's' || ch == 'S') {
                g_sort_by_ram = !g_sort_by_ram;
                qsort(procs, (size_t)nprocs, sizeof(ProcInfo), cmp_proc);
                need_render = true;
            } else if (ch == 't' || ch == 'T') {
                show_procs = !show_procs;
                need_render = true;
            } else if (ch == '+' || ch == '=') {
                interval += 0.5;
                if (interval > 10.0) interval = 10.0;
                next_tick = monotonic_sec() + interval;
                need_render = true;
            } else if (ch == '-' || ch == '_') {
                interval -= 0.5;
                if (interval < 0.5) interval = 0.5;
                next_tick = monotonic_sec() + interval;
                need_render = true;
            } else if (ch == 'r' || ch == 'R') {
                next_tick = 0.0;
            } else if (ch == KEY_RESIZE) {
                need_render = true;
            }
        }

        double now = monotonic_sec();
        if (!paused && now >= next_tick) {
            collect_header(&hdr);
            collect_cpu(&cpu);
            collect_mem(&mem);
            collect_disks(&ds);
            ngpus = collect_gpus(gpus, MAX_GPUS);
            nprocs = show_procs
                         ? collect_procs(procs, MAX_PROCS, prev_procs, &nprev_procs, &prev_proc_time, mem.total_kb)
                         : 0;
            next_tick = now + interval;
            need_render = true;
        }

        if (need_render) {
            render_tui(&hdr, &cpu, &mem, &ds, gpus, ngpus, procs, nprocs, interval, paused, show_procs);
        }
    }

    endwin();
    return 0;
}
