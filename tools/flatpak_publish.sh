#!/bin/sh
# Prépare, depuis un dépôt OSTree construit par flatpak-builder, ce que la release publie :
#   <site>/repo/                 le dépôt Flatpak que les installations interrogent pour les mises à jour
#   <site>/ludodex.flatpakrepo   pour ajouter ce dépôt à la main
#   <bundle>                     le .flatpak de la release, qui connaît l'adresse du dépôt
#
# Usage : tools/flatpak_publish.sh <dépôt> <site> <bundle> <adresse-du-site> <id-de-la-clé-GPG>
# La clé privée (sans phrase secrète) doit être dans le trousseau GPG courant.
set -eu
repo=$1 site=$2 bundle=$3 url=${4%/} key=$5
app=io.github.AdrienPiechocki.Ludodex
flathub=https://dl.flathub.org/repo/flathub.flatpakrepo

public=$(mktemp)
trap 'rm -f "$public"' EXIT
gpg --batch --export "$key" > "$public"
[ -s "$public" ] || { echo "clé GPG introuvable : $key" >&2; exit 1; }

flatpak build-sign --gpg-sign="$key" "$repo"
flatpak build-update-repo --gpg-sign="$key" --title=Ludodex --default-branch=master \
    --generate-static-deltas "$repo"
flatpak build-bundle --repo-url="$url/repo/" --runtime-repo="$flathub" --gpg-keys="$public" \
    "$repo" "$bundle" "$app"

mkdir -p "$site"
cp -r "$repo" "$site/repo"
cat > "$site/ludodex.flatpakrepo" <<REPO
[Flatpak Repo]
Title=Ludodex
Url=$url/repo/
Homepage=https://github.com/AdrienPiechocki/Ludodex
DefaultBranch=master
GPGKey=$(base64 -w0 "$public")
REPO
