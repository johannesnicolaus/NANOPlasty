#!/usr/bin/env bash
# Build the self-contained NANOPlasty engine used by the macOS app:
#   <out>/env/            perl + MCE + Parallel::ForkManager + BLAST+ + kalign + GNU coreutils + pigz
#   <out>/perl_inc.txt    perl's @INC relative to env/ (the app sets PERL5LIB from it, so the
#                         bundle keeps working wherever the .app is moved)
#   <out>/NANOPlasty0.4.pl, <out>/resources/
#
# Usage: desktop/build_engine.sh <out_dir>
# Needs micromamba (or mamba/conda) on PATH. Works on macOS (arm64/x86_64) and Linux for testing.
set -euo pipefail

OUT=${1:?usage: build_engine.sh <out_dir>}
REPO=$(cd "$(dirname "$0")/.." && pwd)
SCRIPT=$(cd "$REPO" && ls NANOPlasty*.pl | sort -V | tail -1)

if command -v micromamba >/dev/null; then MM=micromamba
elif command -v mamba >/dev/null; then MM=mamba
else MM=conda; fi

rm -rf "$OUT"
mkdir -p "$OUT"
OUT=$(cd "$OUT" && pwd)
ENV="$OUT/env"

# coreutils: the script calls GNU 'split --additional-suffix', which BSD split on macOS lacks
"$MM" create -y -p "$ENV" --override-channels -c conda-forge -c bioconda \
    perl "blast>=2.16" kalign3 coreutils pigz

# MCE and Parallel::ForkManager are pure Perl. bioconda's perl-mce is not installable on
# osx-arm64 (it needs perl-socket, which has no osx-arm64 build), so install them from CPAN
# into the bundled perl, as the Dockerfile does. --notest keeps the build fast and offline-safe.
CPANM_DIR=$(mktemp -d)
curl -fsSL https://raw.githubusercontent.com/miyagawa/cpanminus/1.7047/cpanm -o "$CPANM_DIR/cpanm"
PATH="$ENV/bin:$PATH" PERL_CPANM_HOME="$CPANM_DIR/home" PERL5LIB= PERL_LOCAL_LIB_ROOT= PERL_MM_OPT= PERL_MB_OPT= \
    "$ENV/bin/perl" "$CPANM_DIR/cpanm" --notest --no-man-pages MCE Parallel::ForkManager
rm -rf "$CPANM_DIR"

# Record @INC relative to the env, then check everything runs with PERL5LIB set from it
"$ENV/bin/perl" -e 'print "$_\n" for grep { m{^/} } @INC' | sed "s#^$ENV/##" > "$OUT/perl_inc.txt"
cp "$REPO/$SCRIPT" "$OUT/"
cp -R "$REPO/resources" "$OUT/"
chmod +x "$OUT/$SCRIPT"

# Keep only the programs NANOPlasty calls and the libraries they link to, then drop build files
python3 "$REPO/desktop/prune_engine.py" "$ENV"
rm -rf "$ENV/conda-meta" "$ENV/pkgs" "$ENV/include" "$ENV/man" "$ENV/share" "$ENV/ssl" \
       "$ENV/lib/cmake" "$ENV/lib/pkgconfig"
find "$ENV/lib" \( -name '*.a' -o -name '*.a.*' -o -name '*.la' \) -delete
find "$ENV/lib/perl5" \( -name '*.pod' -o -name '*.h' \) -delete

# Strip debug symbols (BLAST's libraries ship with them, ~3x their stripped size).
# On macOS stripping breaks the ad-hoc signature, which Apple Silicon needs to run code: re-sign.
find "$ENV/bin" "$ENV/lib" -type f ! -path '*/perl5/*.pm' -print0 | while IFS= read -r -d '' f; do
    if [ "$(uname)" = Darwin ]; then
        file -b "$f" | grep -q Mach-O || continue
        strip -x "$f" 2>/dev/null || true
        codesign --force --sign - "$f" 2>/dev/null
    else
        file -b "$f" | grep -q ELF || continue
        strip --strip-unneeded "$f" 2>/dev/null || true
    fi
done

# Smoke test from a moved copy with a clean environment, the way the app runs it:
# proves the bundle is relocatable and that pruning kept everything a real run needs
MOVED=$(mktemp -d)/engine
cp -R "$OUT" "$MOVED"
MENV="$MOVED/env"
PERL5LIB=$(sed "s#^#$MENV/#" "$OUT/perl_inc.txt" | paste -sd: -)
WORK=$(mktemp -d)
env -i HOME="$HOME" PATH="$MENV/bin:/usr/bin:/bin" PERL5LIB="$PERL5LIB" LC_ALL=C sh -c "
    set -e
    cd '$WORK'
    command -v blastn makeblastdb kalign perl split pigz
    blastn -version | head -1
    split --version | head -1
    perl -MMCE::Child -MMCE::Channel -MParallel::ForkManager -MDigest::MD5 -MTime::HiRes -e 'print qq{Perl modules OK\n}'
    perl -c '$MOVED/$SCRIPT'
    head -c 20000 '$MOVED/resources/chloro_seeds.fasta' | awk '/^>/{n++} n<=3' > seqs.fa
    makeblastdb -in seqs.fa -dbtype nucl -out db > /dev/null
    blastn -query seqs.fa -db db -outfmt 6 -max_target_seqs 5 > hits.tsv
    test -s hits.tsv && echo 'blastn OK'
    kalign --type dna --format clustal -i seqs.fa -o aln.txt > /dev/null 2>&1
    test -s aln.txt && echo 'kalign OK'
    printf 'a\nb\nc\nd\n' > s.txt && split --additional-suffix=x.fasta -l 2 s.txt part_ && ls part_aax.fasta > /dev/null && echo 'split OK'
    gzip -c s.txt > s.gz && pigz -dc s.gz | grep -q d && echo 'pigz OK'
"
rm -rf "$(dirname "$MOVED")" "$WORK"
du -sh "$OUT"
