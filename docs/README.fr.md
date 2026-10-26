# TG Joiner Web

🌍 **Langue :** [English](../README.md) | [Nederlands](README.nl.md) | [Español](README.es.md) | [Deutsch](README.de.md) | **Français** | [中文](README.zh.md) | [日本語](README.ja.md)

Un petit outil web qui fonctionne **sur votre propre ordinateur** (Windows, macOS, Linux) et aide à rechercher dans les groupes Telegram publics : récupérer les infos de groupes et les membres visibles, les rechercher, lire les messages, consulter les profils et découvrir de nouveaux groupes. Pas d'Excel, pas de macros, pas de cloud : tout reste sur votre PC.

---

## ⚠️ À lire d'abord

**1. Usage légitime uniquement.** N'utilisez cet outil qu'à des fins légales (par exemple recherche, journalisme, sécurité, modération de vos propres communautés). Respectez les conditions d'utilisation de Telegram et la législation sur la vie privée qui vous concerne (RGPD dans l'UE). Vous êtes responsable de ce que vous en faites. Ne l'utilisez pas pour du harcèlement, du stalking, du spam ou pour collecter des données de personnes à des fins abusives.

**2. Vie privée.**
* Les données (groupes, noms de membres, messages, paramètres) sont stockées **uniquement sur votre PC**, dans le dossier `data/`. Les secrets sont chiffrés. Rien n'est envoyé à qui que ce soit, sauf à Telegram lui-même.
* Les listes de membres, les messages et les exports CSV contiennent des **données personnelles** d'autres personnes. Conservez-les en sécurité, ne les partagez pas et supprimez-les dès que vous n'en avez plus besoin.
* **Ne partagez jamais** votre `api_id`, votre `api_hash`, le dossier `data/` ni `local.key`. Ne les publiez pas sur GitHub (`data/` figure déjà dans `.gitignore`).
* Utilisez **Paramètres → Factory Reset** pour tout effacer de façon sécurisée quand vous avez terminé.

**3. Telegram peut limiter ou bannir votre compte.** Récupérer beaucoup d'informations en peu de temps déclenche la protection anti-flood de Telegram (vous verrez des messages « FloodWait ») et peut entraîner des restrictions ou un bannissement définitif, surtout si cela ressemble à du scraping ou du spam.
* **Utilisez un compte Telegram jetable (burner)** (son propre numéro/SIM, sans lien avec votre vraie identité ni votre compte principal). **N'utilisez jamais votre compte principal.**
* Travaillez par petits lots, ne lancez pas de nombreuses tâches à la suite et arrêtez-vous et attendez si vous voyez des avertissements de flood.
* Aucune garantie qu'un compte reste sûr. L'utilisation se fait à vos propres risques.

---

## 🚀 Démarrage rapide

### 🪟 Windows (dans cet ordre exact)

1. **Installez Python** depuis <https://www.python.org/downloads/> (version 3.10 ou plus récente). Pendant l'installation, cochez **« Add python.exe to PATH »**.
2. **Téléchargez** le projet : bouton vert **Code** → **Download ZIP**.
3. ⚠️ **N'extrayez PAS encore le ZIP. Débloquez-le d'abord :**
   * Clic droit sur le fichier `.zip` téléchargé → **Propriétés**.
   * En bas de l'onglet *Général*, cochez **Débloquer**.
   * Cliquez sur **Appliquer**, puis **OK**.
   * (Si vous ne voyez pas cette case, le fichier n'est pas bloqué et vous pouvez continuer.)
4. **Extrayez** le ZIP (clic droit → *Extraire tout…*).
5. Ouvrez le dossier extrait, puis le dossier `tg_joiner_web`, et **double-cliquez sur `start_windows.bat`**.
   * Au premier lancement, les paquets nécessaires sont installés (internet requis, ça prend une minute).
   * Si une fenêtre bleue « Windows a protégé votre ordinateur » apparaît : **Informations complémentaires → Exécuter quand même**.
6. Le navigateur s'ouvre automatiquement. Sinon, copiez le **lien de démarrage** (`http://localhost:5000/go/...`) de la fenêtre noire dans votre navigateur. La clé du lien change à chaque démarrage.
7. Pour arrêter : appuyez sur `Ctrl+C` dans la fenêtre noire ou fermez-la.

### 🍎 macOS

1. Installez Python 3 (<https://www.python.org/downloads/>).
2. Téléchargez et décompressez le projet.
3. Double-cliquez sur `start_mac.command` (la première fois : clic droit → **Ouvrir**).

### 🐧 Linux / démarrage manuel (tout système)

```bash
cd tg_joiner_web
python -m pip install -r requirements.txt
python run.py
```

### 🐳 Docker (pour un serveur partagé)

```bash
cd tg_joiner_web
docker compose up -d --build
```
Démarre en mode `accounts` (connexion par nom d'utilisateur + mot de passe). Créez un utilisateur avec `python manage.py add-user <nom>`. Placez HTTPS devant (`TGJ_HTTPS=1`, `TGJ_ALLOWED_HOSTS=...`).

---

## 🔑 Première utilisation : connecter votre compte Telegram (burner)

1. Connectez-vous sur <https://my.telegram.org> avec le numéro de téléphone de votre compte **burner**.
2. Ouvrez **API development tools** et créez une application (le nom importe peu).
3. Copiez votre **API ID** et votre **API Hash**.
4. Dans TG Joiner, allez dans la section Telegram, collez l'API ID et l'API Hash, saisissez le numéro de téléphone (format international, p. ex. `+33612345678`) et le code de connexion envoyé par Telegram (plus votre mot de passe de double authentification si vous en avez un).
5. Ajoutez des liens de groupes (`https://t.me/...`) et c'est parti.

---

## ✨ Que peut-il faire ?

| Fonction | Description |
|---|---|
| **Groupes** | Ajouter des liens de groupes, récupérer le titre, le nombre de membres et les membres visibles. Rechercher dans vos groupes par partie du nom ou du lien (`@nom` et `t.me/nom` fonctionnent aussi). |
| **Recherche** | Trouver des membres par nom ou nom d'utilisateur dans tous les groupes ou un seul. Export CSV. |
| **Messages** | Récupérer les messages d'un groupe et voir qui a envoyé combien et quoi. |
| **Utilisateurs** | Ouvrir le profil Telegram d'une personne issue de vos groupes enregistrés. |
| **Découvrir** | Chercher sur Telegram (et dans vos groupes / cibles supplémentaires) des groupes dont le plus ancien message visible date d'au plus 7 jours, pour trouver de nouveaux groupes. |
| **E-mail** | E-mail programmé avec les groupes nouvellement découverts, via Outlook sur ce PC (Windows, Outlook classique) ou SMTP. |
| **7 langues** | Anglais, néerlandais, espagnol, allemand, français, chinois et japonais. Changement dans l'en-tête. |
| **Factory Reset** | Termine la session Telegram, écrase et supprime toutes les données, vérifie qu'il ne reste rien et redémarre le programme. |

L'outil **lit** des informations. Il n'envoie pas de messages et ne rejoint pas de groupes.

---

## 🔒 Deux modes

| | `local` (par défaut) | `accounts` |
|---|---|---|
| Pour | une personne sur son propre PC | serveur partagé pour plusieurs personnes |
| Connexion | aucune, seulement le lien de démarrage | nom d'utilisateur + mot de passe (12 caractères min., blocage après 5 essais) |
| Réseau | uniquement `127.0.0.1` (ce PC) | HTTPS requis devant |
| Démarrage | `python run.py` | `TGJ_MODE=accounts python run.py` + `python manage.py add-user <nom>` |

---

## 🧹 Factory Reset et nettoyage

Paramètres → Factory Reset (tapez `RESET`). Tout ce qui se trouve dans l'application est écrasé puis supprimé, et le programme redémarre. Toute l'installation d'un coup : arrêtez le serveur, puis `python manage.py reset-all --yes`.

Ce que l'application **ne peut pas** faire à votre place :

| Où | Que faire |
|---|---|
| Exports CSV dans Téléchargements | les supprimer vous-même |
| Onglet / historique du navigateur | fermer l'onglet, effacer l'historique si besoin |
| Espace disque libre (Windows) | lancer `wipe_free_space.bat` (lent) |
| SSD, fichier d'échange, hibernation | activer BitLocker (Windows) / FileVault (Mac) |
| Sauvegardes / Time Machine | les supprimer vous-même |

---

## 🛠️ Dépannage

* **« python is not recognized »** : réinstallez Python en cochant *Add python.exe to PATH*, ou utilisez le lanceur `py`.
* **`pip.exe` bloqué / « DLL load failed »** : utilisez `python -m pip install -r requirements.txt`. L'application n'utilise que des paquets Python purs.
* **Port 5000 déjà utilisé** : TG Joiner tourne probablement déjà. Fermez l'autre fenêtre ou démarrez avec `TGJ_PORT=5001`.
* **Windows bloque encore `start_windows.bat`** : clic droit sur le fichier → **Propriétés** → **Débloquer**, ou **Informations complémentaires → Exécuter quand même**.
* **FloodWait / compte limité** : arrêtez, attendez et utilisez des lots plus petits. Voir les avertissements ci-dessus.

## 🧪 Tests

```bash
cd tg_joiner_web
python -m pip install pytest
python -m pytest tests -q
```

## 📄 Avertissement

Ce logiciel est fourni « tel quel », sans garantie. Les auteurs ne sont pas responsables des abus, des comptes Telegram bannis ou limités, ni d'aucun dommage. Utilisez-le uniquement de façon légale et conformément aux conditions de Telegram et à la législation applicable sur la vie privée.
