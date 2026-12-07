mito_plant BLAST database (2026-12-06) = resources/mito_plant_db_fixed (256 sequences, 73,256,358 bp: the 2026-11-08
database with one mitogenome per family, plus 3 orchids) + 474 mitogenomes (1,176 records, 224,809,320 bp) from NCBI
RefSeq and GenBank -> 1,432 sequences, 298,065,678 bp, 303 families (was 202).
Built with: makeblastdb -dbtype nucl -parse_seqids -blastdb_version 5 -title mito_plant (the old sequences exported
from mito_plant_db_fixed with blastdbcmd -entry all -outfmt %f). The added genomes, with their family, source,
accessions and low-complexity share, are listed in mito_plant_db_fixed2_added.tsv.

Why: one mitogenome per family is not enough for the read terminal check (MITO_PLANT_READ_CHECK, a 5,001 bp window
at each read end must be >= 40 % covered by dc-megablast hits). Intergenic mito DNA differs between genera, so real mito
reads were rejected: Arabidopsis thaliana HiFi reads 25.8 % (the only Brassicaceae was Descurainia sophia), wheat ONT
52.7 %, lettuce ONT 18.7 %.

Which genomes were added:
- Candidates: all Viridiplantae mitochondrion records in NCBI with "complete genome", "chromosome ..." or
  "mitochondri... complete sequence" in the title (no gene, partial, spacer, plasmid, contig/scaffold or UNVERIFIED
  records), grouped per species and submission; land plants >= 60 kb, at most 4 Mb.
- Per family up to 8 genera in total (the genera already in the database count), one genome per genus (RefSeq first,
  then the smaller genome). Genera are added in turn by taxonomic spread: next is the genus whose NCBI lineage shares
  the fewest levels with the genera already in (so different tribes/subfamilies first).
- Genome sets with > 10 % low-complexity sequence (dustmasker) are left out: the check BLASTs with -dust no, and
  Cephalotaxus fortunei (PZ534016.1, 44 % low-complexity) alone drew 360,000 of 405,000 hits from nuclear read
  windows and made their BLAST 10x slower. 45 such sets were skipped, in 12 families (Taxaceae and 11 families of
  AT-rich green algae); the family got its next genus instead, where it had one.
- Left out on purpose, the genera of the benchmark species, so the benchmark samples are tested as a species whose
  genus is not in the database: Arabidopsis, Nicotiana, Lactuca, Cucumis, Capsicum, Triticum, Sesbania, Citrullus.
  (Citrullus lanatus NC_014043.1 was already in the 2026-11-08 database and is kept.)

Tests (dc-megablast with the script's settings; a read fails when either 5 kb end window is < 2,000 bp covered):
                                       mito_plant_db_fixed   mito_plant_db_fixed2
  Arabidopsis Tul-0 HiFi, 400 mito reads      25.8 % rejected       6.2 % rejected
  same, 400 nuclear reads                      0.0 % passed         0.5 % passed
  same, 215 plastid reads                    100 % passed          100 % passed (also before: the check never
                                                                                  rejected plastid reads)
  ONT mito reads, 150 per species (reads >= 90 % covered by the sample's own mito reference):
    Arabidopsis 1811 27.3 -> 9.3 %, wheat 1806 52.7 -> 5.3 %, lettuce 1801 18.7 -> 0 %, Sesbania 1802 4.0 -> 0 %,
    Capsicum 1804 1.3 -> 0 %, tobacco 1808 4.7 -> 4.7 %, Citrullus 1813 0 -> 0 %, cucumber 1803 94.7 -> 94.0 %
    (the 1.6 Mb Cucumis mitogenome is mostly genus-specific DNA; only Cucumis itself would help)
  ONT 1802 nuclear reads, 400                  0.2 % passed         0.2 % passed
  BLAST time: mito read windows about 1.8x, nuclear read windows about 4.4x (cheaper per window).

NANOPlasty reads resources/mito_plant_db/mito_plant: to use this one, swap the folders, e.g.
  mv mito_plant_db mito_plant_db_20261108; mv mito_plant_db_fixed2 mito_plant_db
