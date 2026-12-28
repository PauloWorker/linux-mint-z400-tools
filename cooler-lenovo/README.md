# Controle Automático do Cooler Lenovo (`lenovo-fan-guard`)

Daemon nativo em **C** (~15 KB, < 1 MB de RAM) que controla o perfil de ventoinha do EC da Lenovo (`/sys/bus/platform/drivers/ideapad_acpi/VPC2004:00/fan_mode`):

- **Ativa `fan_mode = 4` (Resfriamento Reforçado)** automaticamente quando qualquer núcleo atinge **≥ 2,5 GHz** (batendo o teto de 2,6 GHz) ou temperatura **≥ 74°C**.
- **Volta para `fan_mode = 1` (Padrão)** após **15 segundos contínuos** abaixo de **2,2 GHz** e **< 66°C** (histerese sem ficar oscilando).

*(Nota de hardware: o Lenovo IdeaPad Z400 Touch não expõe controle manual de porcentagem PWM no Linux; `fan_mode = 4` é o perfil nativo mais forte suportado pelo EC da placa-mãe.)*

## Comandos (`cooler-modo`)
```bash
cooler-modo            # mostra status atual do cooler, clock e temperatura
cooler-modo auto       # modo automático (padrão ativo)
cooler-modo forte      # força resfriamento reforçado (fan_mode=4)
cooler-modo padrao     # força modo padrão equilibrado (fan_mode=1)
cooler-modo silencioso # força modo silencioso (fan_mode=0)
```
