# Vendored CGenFF converter

`cgenff_charmm2gmx.py` is the Lemkul Lab script used to convert a CGenFF server `.str`/`.mol2`
pair into GROMACS topology and coordinates. It is included unmodified from
<https://github.com/Lemkul-Lab/cgenff_charmm2gmx> at commit
`f71070b0ce1c256754c486e3b0b6490a5ed481f8` (file sha256
`96b760436327548c7581b33956fb3e14869eefbb8c3b7c1159530abcd74d603a`).

The script needs `numpy` and `networkx`. `dashboard/models/molecules/cgenff.py` runs it in a
temporary directory; a run never edits the molecule folder.

The upstream repository's LICENSE file (copied beside the script) is MIT. The script's own header
states AGPLv3; the header is preserved verbatim with the upstream file.
