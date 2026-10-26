# TG Joiner Web

🌍 **Idioma:** [English](../README.md) | [Nederlands](README.nl.md) | **Español** | [Deutsch](README.de.md) | [Français](README.fr.md) | [中文](README.zh.md) | [日本語](README.ja.md)

Una pequeña herramienta web que se ejecuta **en tu propio ordenador** (Windows, macOS, Linux) y te ayuda a investigar grupos públicos de Telegram: obtener información de grupos y miembros visibles, buscar, leer mensajes, consultar perfiles y descubrir grupos nuevos. Sin Excel, sin macros, sin nube: todo se queda en tu PC.

---

## ⚠️ Lee esto primero

**1. Solo para fines legítimos.** Usa esta herramienta únicamente con fines legales (por ejemplo investigación, periodismo, seguridad, moderación de tus propias comunidades). Respeta las condiciones de uso de Telegram y la legislación de privacidad aplicable (RGPD en la UE). Eres responsable de lo que hagas con ella. No la uses para acoso, stalking, spam ni para recopilar datos de personas con fines abusivos.

**2. Privacidad.**
* Los datos (grupos, nombres de miembros, mensajes, ajustes) se guardan **solo en tu PC**, en la carpeta `data/`. Los secretos están cifrados. No se envía nada a nadie, salvo a Telegram.
* Las listas de miembros, los mensajes y las exportaciones CSV contienen **datos personales** de otras personas. Guárdalos de forma segura, no los compartas y bórralos cuando ya no los necesites.
* **Nunca compartas** tu `api_id`, tu `api_hash`, la carpeta `data/` ni `local.key`. No los subas a GitHub (`data/` ya está en `.gitignore`).
* Usa **Ajustes → Factory Reset** para borrar todo de forma segura cuando termines.

**3. Telegram puede limitar o bloquear tu cuenta.** Pedir mucha información en poco tiempo activa la protección anti-flood de Telegram (verás avisos "FloodWait") y puede provocar restricciones o un bloqueo permanente, sobre todo si parece scraping o spam.
* **Usa una cuenta de Telegram desechable (burner)** (con su propio número/SIM, sin relación con tu identidad real ni con tu cuenta principal). **Nunca uses tu cuenta principal.**
* Trabaja en lotes pequeños, no lances muchas tareas seguidas y detente y espera si ves avisos de flood.
* No hay garantía de que una cuenta se mantenga a salvo. Úsalo bajo tu propia responsabilidad.

---

## 🚀 Inicio rápido

### 🪟 Windows (sigue exactamente este orden)

1. **Instala Python** desde <https://www.python.org/downloads/> (versión 3.10 o superior). Durante la instalación marca **"Add python.exe to PATH"**.
2. **Descarga** este proyecto: botón verde **Code** → **Download ZIP**.
3. ⚠️ **NO extraigas todavía el ZIP. Primero desbloquéalo:**
   * Clic derecho en el archivo `.zip` descargado → **Propiedades**.
   * En la parte inferior de la pestaña *General*, marca **Desbloquear**.
   * Pulsa **Aplicar** y luego **Aceptar**.
   * (Si no ves esa casilla, el archivo no está bloqueado y puedes continuar.)
4. **Extrae** el ZIP (clic derecho → *Extraer todo…*).
5. Abre la carpeta extraída, luego la carpeta `tg_joiner_web`, y **haz doble clic en `start_windows.bat`**.
   * La primera vez se instalan los paquetes necesarios (requiere internet, tarda un minuto).
   * Si aparece una ventana azul "Windows protegió su PC": pulsa **Más información → Ejecutar de todas formas**.
6. El navegador se abre automáticamente. Si no, copia el **enlace de inicio** (`http://localhost:5000/go/...`) de la ventana negra en tu navegador. La clave del enlace cambia en cada inicio.
7. Para detenerlo: pulsa `Ctrl+C` en la ventana negra o ciérrala.

### 🍎 macOS

1. Instala Python 3 (<https://www.python.org/downloads/>).
2. Descarga y descomprime el proyecto.
3. Haz doble clic en `start_mac.command` (la primera vez: clic derecho → **Abrir**).

### 🐧 Linux / inicio manual (cualquier sistema)

```bash
cd tg_joiner_web
python -m pip install -r requirements.txt
python run.py
```

### 🐳 Docker (para un servidor compartido)

```bash
cd tg_joiner_web
docker compose up -d --build
```
Arranca en modo `accounts` (inicio de sesión con usuario + contraseña). Crea un usuario con `python manage.py add-user <nombre>`. Pon HTTPS delante (`TGJ_HTTPS=1`, `TGJ_ALLOWED_HOSTS=...`).

---

## 🔑 Primer uso: conecta tu cuenta de Telegram (burner)

1. Inicia sesión en <https://my.telegram.org> con el número de teléfono de tu cuenta **burner**.
2. Abre **API development tools** y crea una aplicación (el nombre da igual).
3. Copia tu **API ID** y tu **API Hash**.
4. En TG Joiner, ve a la sección de Telegram, pega el API ID y el API Hash, introduce el número de teléfono (formato internacional, p. ej. `+34612345678`) y el código de acceso que te envía Telegram (más tu contraseña de dos pasos si la tienes).
5. Añade enlaces de grupos (`https://t.me/...`) y empieza.

---

## ✨ ¿Qué puede hacer?

| Función | Descripción |
|---|---|
| **Grupos** | Añadir enlaces de grupos, obtener título, número de miembros y miembros visibles. Busca en tus grupos por parte del nombre o del enlace (también funcionan `@nombre` y `t.me/nombre`). |
| **Búsqueda** | Encontrar miembros por nombre o nombre de usuario en todos los grupos o en uno. Exportar a CSV. |
| **Mensajes** | Obtener mensajes de un grupo y ver quién envió cuántos y cuáles. |
| **Usuarios** | Abrir el perfil de Telegram de una persona de tus grupos guardados. |
| **Descubrir** | Buscar en Telegram (y en tus grupos / objetivos extra) grupos cuyo mensaje visible más antiguo tenga como máximo 7 días, para encontrar grupos nuevos. |
| **Correo** | Correo programado con los grupos recién descubiertos, mediante Outlook en este PC (Windows, Outlook clásico) o SMTP. |
| **7 idiomas** | Inglés, neerlandés, español, alemán, francés, chino y japonés. Cámbialo en la cabecera. |
| **Factory Reset** | Cierra la sesión de Telegram, sobrescribe y elimina todos los datos, verifica que no queda nada y reinicia el programa. |

La herramienta **lee** información. No envía mensajes ni se une a grupos.

---

## 🔒 Dos modos

| | `local` (por defecto) | `accounts` |
|---|---|---|
| Para | una persona en su propio PC | servidor compartido para varias personas |
| Acceso | ninguno, solo el enlace de inicio | usuario + contraseña (mín. 12 caracteres, bloqueo tras 5 intentos) |
| Red | solo `127.0.0.1` (este PC) | requiere HTTPS delante |
| Inicio | `python run.py` | `TGJ_MODE=accounts python run.py` + `python manage.py add-user <nombre>` |

---

## 🧹 Factory Reset y limpieza

Ajustes → Factory Reset (escribe `RESET`). Todo lo que hay dentro de la app se sobrescribe y se elimina, y el programa se reinicia. Toda la instalación de una vez: detén el servidor y ejecuta `python manage.py reset-all --yes`.

Lo que la app **no** puede hacer por ti:

| Dónde | Qué hacer |
|---|---|
| Exportaciones CSV en Descargas | bórralas tú mismo |
| Pestaña / historial del navegador | cierra la pestaña y borra el historial si hace falta |
| Espacio libre en disco (Windows) | ejecuta `wipe_free_space.bat` (lento) |
| SSD, archivo de paginación, hibernación | activa BitLocker (Windows) / FileVault (Mac) |
| Copias de seguridad / Time Machine | bórralas tú mismo |

---

## 🛠️ Solución de problemas

* **"python is not recognized"**: reinstala Python y marca *Add python.exe to PATH*, o usa el lanzador `py`.
* **`pip.exe` bloqueado / "DLL load failed"**: usa `python -m pip install -r requirements.txt`. La app solo usa paquetes de Python puro.
* **Puerto 5000 en uso**: probablemente TG Joiner ya se está ejecutando. Cierra la otra ventana o inicia con `TGJ_PORT=5001`.
* **Windows sigue bloqueando `start_windows.bat`**: clic derecho en el archivo → **Propiedades** → **Desbloquear**, o usa **Más información → Ejecutar de todas formas**.
* **FloodWait / cuenta limitada**: detente, espera y usa lotes más pequeños. Mira las advertencias de arriba.

## 🧪 Pruebas

```bash
cd tg_joiner_web
python -m pip install pytest
python -m pytest tests -q
```

## 📄 Descargo de responsabilidad

Este software se proporciona "tal cual", sin garantía. Los autores no se hacen responsables del mal uso, de cuentas de Telegram bloqueadas o limitadas, ni de ningún daño. Úsalo solo de forma legal y conforme a las condiciones de Telegram y a la legislación de privacidad aplicable.
