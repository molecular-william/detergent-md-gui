// Real files embedded so the standalone viewer has a demo without a server or file picker.
// Generated from the DDM, OM, UDM, FC12 and FC16 initial parameterizations in this checkout.
window.CG_COMPARE_DEMO = {
  "maltosides": {
    "label": "Maltosides (DDM \u00b7 OM \u00b7 UDM)",
    "models": [
      {
        "folderName": "DDM_CG_20261021",
        "topologyName": "DDM_initial.itp",
        "itpText": "; Carbohydrate paper architecture; linkage parameters are AA-fit hypotheses.\n; Ring constraints: mean raw AA COG distances x 1.15; links remain unscaled.\n[ moleculetype ]\nDDM 1\n\n[ atoms ]\n1 SP1r 1 DDM B01 1 0 54\n2 SP1r 1 DDM B02 2 0 54\n3 SP1r 1 DDM B03 3 0 54\n4 TC4 1 DDM B04 4 0 0\n5 SN6 1 DDM B05 5 0 54\n6 SP4r 1 DDM B06 6 0 54\n7 SP1r 1 DDM B07 7 0 54\n8 TC4 1 DDM B08 8 0 0\n9 C1 1 DDM B09 9 0 72\n10 C1 1 DDM B10 10 0 72\n11 C1 1 DDM B11 11 0 72\n\n[ constraints ]\n1 2 1 0.270723\n1 3 1 0.350313\n2 3 1 0.268049\n5 6 1 0.278928\n5 7 1 0.373068\n6 7 1 0.299312\n\n[ bonds ]\n1 11 1 0.429375 5000 ; B01_B11\n2 5 1 0.269607 5000 ; B02_B05\n9 10 1 0.402859 5000 ; B09_B10\n10 11 1 0.445483 5000 ; B10_B11\n\n[ angles ]\n2 1 11 1 146.61417 25 ; B02_B01_B11\n3 1 11 1 97.40652 25 ; B03_B01_B11\n1 2 5 1 167.72260 25 ; B01_B02_B05\n3 2 5 1 113.81847 25 ; B03_B02_B05\n2 5 6 1 134.46884 25 ; B02_B05_B06\n2 5 7 1 96.45446 25 ; B02_B05_B07\n9 10 11 1 148.77572 25 ; B09_B10_B11\n1 11 10 1 155.38373 25 ; B01_B11_B10\n\n[ dihedrals ]\n1 2 5 6 1 -124.88240 5 1 ; B01_B02_B05_B06\n\n[ virtual_sitesn ]\n4 1 1 2 3\n8 1 5 6 7\n\n[ exclusions ]\n4 1 2 3\n8 5 6 7\n",
        "coordinateName": "mapped.gro",
        "groText": "Written by MDAnalysis\n   11\n    1DDM    B01    1   3.176   2.874   1.354\n    1DDM    B02    2   3.481   2.957   1.301\n    1DDM    B03    3   3.284   3.132   1.130\n    1DDM    B04    4   3.314   2.988   1.262\n    1DDM    B05    5   3.755   3.020   1.284\n    1DDM    B06    6   3.843   3.284   1.320\n    1DDM    B07    7   3.737   3.287   1.035\n    1DDM    B08    8   3.778   3.197   1.213\n    1DDM    B09    9   2.096   2.618   1.686\n    1DDM    B10   10   2.368   2.793   1.332\n    1DDM    B11   11   2.750   2.989   1.250\n   3.95527   3.95527   2.79680   0.00000   0.00000   0.00000   0.00000   1.97764   1.97764\n",
        "mappingName": "mapping.map",
        "mapText": "[ molecule ]\nLIG1 DDM\n\n[ martini ]\nB01 B02 B03 B05 B06 B07 B09 B10 B11\n\n[ atoms ]\n1\tC\tB09\n2\tC1\tB09\n3\tC2\tB09\n4\tC3\tB09\n5\tC4\tB10\n6\tC5\tB10\n7\tC6\tB10\n8\tC7\tB10\n9\tC8\tB11\n10\tC9\tB11\n11\tC10\tB11\n12\tC11\tB11\n13\tO\tB01\n14\tC12\tB01\n15\tO1\tB03\n16\tC13\tB03\n17\tC14\tB03\n18\tO2\tB03\n19\tC15\tB02\n20\tO3\tB02\n21\tC16\tB05\n22\tO4\tB07\n23\tC17\tB07\n24\tC18\tB07\n25\tO5\tB07\n26\tC19\tB06\n27\tO6\tB06\n28\tC20\tB06\n29\tO7\tB06\n30\tC21\tB05\n31\tO8\tB05\n32\tC22\tB02\n33\tO9\tB02\n34\tC23\tB01\n35\tO10\tB01\n"
      },
      {
        "folderName": "OM-mapping-builder-v0-1",
        "topologyName": "OM_initial.itp",
        "itpText": "; Automatic initial parameterization (builder v0.1)\n[ moleculetype ]\nOM 1\n\n[ atoms ]\n1 SP1r 1 OM B01 1 0 54\n2 SP1r 1 OM B02 2 0 54\n3 SP1r 1 OM B03 3 0 54\n4 TC4 1 OM B04 4 0 0\n5 SN6 1 OM B05 5 0 54\n6 SP4r 1 OM B06 6 0 54\n7 SP1r 1 OM B07 7 0 54\n8 TC4 1 OM B08 8 0 0\n9 C1 1 OM B09 9 0 72\n10 C1 1 OM B10 10 0 72\n\n[ constraints ]\n1 2 1 0.361 ; fit_1\n1 3 1 0.411 ; fit_2\n2 3 1 0.338 ; fit_3\n5 6 1 0.318 ; fit_4\n5 7 1 0.434 ; fit_5\n6 7 1 0.337 ; fit_6\n\n[ bonds ]\n1 10 1 0.435 5000 ; fit_7\n2 5 1 0.369 6200\n9 10 1 0.5 2800\n\n[ angles ]\n2 1 10 1 125 25 ; fit_8\n3 1 10 1 77.6 25 ; fit_9\n1 2 5 1 65 40\n3 2 5 1 65 40\n2 5 6 1 71 60\n2 5 7 1 73 73\n1 10 9 1 165 25 ; fit_10\n\n[ dihedrals ]\n2 5 7 6 1 5 10 1\n\n[ virtual_sitesn ]\n4 1 1 2 3\n8 1 5 6 7\n\n[ exclusions ]\n4 1 2 3\n8 5 6 7\n",
        "coordinateName": "mapped.gro",
        "groText": "Written by MDAnalysis\n   10\n    1OM     B01    1   3.097   3.258   1.665\n    1OM     B02    2   3.246   2.989   1.730\n    1OM     B03    3   3.226   3.020   1.434\n    1OM     B04    4   3.189   3.089   1.609\n    1OM     B05    5   3.331   2.752   1.834\n    1OM     B06    6   3.570   2.637   1.767\n    1OM     B07    7   3.449   2.599   1.508\n    1OM     B08    8   3.450   2.663   1.703\n    1OM     B09    9   2.544   3.329   0.990\n    1OM     B10   10   2.917   3.400   1.307\n   3.98117   3.98117   2.81512   0.00000   0.00000   0.00000   0.00000   1.99059   1.99059\n",
        "mappingName": "mapping.map",
        "mapText": "[ molecule ]\nLIG1 OM\n\n[ martini ]\nB01 B02 B03 B05 B06 B07 B09 B10\n\n[ atoms ]\n1\tC\tB09\n2\tC1\tB09\n3\tC2\tB09\n4\tC3\tB09\n5\tC4\tB10\n6\tC5\tB10\n7\tC6\tB10\n8\tC7\tB10\n9\tO\tB01\n10\tC8\tB01\n11\tO1\tB03\n12\tC9\tB03\n13\tC10\tB03\n14\tO2\tB03\n15\tC11\tB02\n16\tO3\tB02\n17\tC12\tB05\n18\tO4\tB07\n19\tC13\tB07\n20\tC14\tB07\n21\tO5\tB07\n22\tC15\tB06\n23\tO6\tB06\n24\tC16\tB06\n25\tO7\tB06\n26\tC17\tB05\n27\tO8\tB05\n28\tC18\tB02\n29\tO9\tB02\n30\tC19\tB01\n31\tO10\tB01\n"
      },
      {
        "folderName": "UDM-carbohydrate-draft",
        "topologyName": "UDM_initial.itp",
        "itpText": "; Carbohydrate paper architecture; linkage parameters are AA-fit hypotheses.\n; Ring constraints: mean raw AA COG distances x 1.15; links remain unscaled.\n[ moleculetype ]\nUDM 1\n\n[ atoms ]\n1 SP1r 1 UDM B01 1 0 54\n2 SP1r 1 UDM B02 2 0 54\n3 SP1r 1 UDM B03 3 0 54\n4 TC4 1 UDM B04 4 0 0\n5 SN6 1 UDM B05 5 0 54\n6 SP4r 1 UDM B06 6 0 54\n7 SP1r 1 UDM B07 7 0 54\n8 TC4 1 UDM B08 8 0 0\n9 C1 1 UDM B09 9 0 72\n10 C1 1 UDM B10 10 0 72\n11 SC1 1 UDM B11 11 0 54\n\n[ constraints ]\n1 2 1 0.296216\n1 3 1 0.396915\n2 3 1 0.299345\n5 6 1 0.320715\n5 7 1 0.427929\n6 7 1 0.343376\n\n[ bonds ]\n1 11 1 0.375700 5000 ; B01_B11\n2 5 1 0.329795 5000 ; B02_B05\n9 10 1 0.463744 5000 ; B09_B10\n10 11 1 0.345395 5000 ; B10_B11\n\n[ angles ]\n2 1 11 1 128.25219 25 ; B02_B01_B11\n3 1 11 1 88.52232 25 ; B03_B01_B11\n1 2 5 1 120.61854 25 ; B01_B02_B05\n3 2 5 1 116.86851 25 ; B03_B02_B05\n2 5 6 1 124.92155 25 ; B02_B05_B06\n2 5 7 1 84.23329 25 ; B02_B05_B07\n9 10 11 1 164.58299 25 ; B09_B10_B11\n1 11 10 1 95.27364 25 ; B01_B11_B10\n\n[ dihedrals ]\n1 2 5 6 1 -91.25693 5 1 ; B01_B02_B05_B06\n\n[ virtual_sitesn ]\n4 1 1 2 3\n8 1 5 6 7\n\n[ exclusions ]\n4 1 2 3\n8 5 6 7\n",
        "coordinateName": "mapped.gro",
        "groText": "Written by MDAnalysis\n   11\n    1UDM    B01    1   3.447   3.039   1.108\n    1UDM    B02    2   3.465   3.081   1.350\n    1UDM    B03    3   3.278   2.849   1.299\n    1UDM    B04    4   3.397   2.990   1.252\n    1UDM    B05    5   3.580   3.045   1.612\n    1UDM    B06    6   3.491   2.878   1.824\n    1UDM    B07    7   3.228   2.981   1.748\n    1UDM    B08    8   3.433   2.968   1.728\n    1UDM    B09    9   2.419   2.765   1.060\n    1UDM    B10   10   2.803   3.064   1.132\n    1UDM    B11   11   3.104   3.216   1.068\n   3.97395   3.97395   2.81001   0.00000   0.00000   0.00000   0.00000   1.98697   1.98697\n",
        "mappingName": "mapping.map",
        "mapText": "[ molecule ]\nLIG1 UDM\n\n[ martini ]\nB01 B02 B03 B05 B06 B07 B09 B10 B11\n\n[ atoms ]\n1\tC\tB09\n2\tC1\tB09\n3\tC2\tB09\n4\tC3\tB09\n5\tC4\tB10\n6\tC5\tB10\n7\tC6\tB10\n8\tC7\tB10\n9\tC8\tB11\n10\tC9\tB11\n11\tC10\tB11\n12\tO\tB01\n13\tC11\tB01\n14\tO1\tB03\n15\tC12\tB03\n16\tC13\tB03\n17\tO2\tB03\n18\tC14\tB02\n19\tO3\tB02\n20\tC15\tB05\n21\tO4\tB07\n22\tC16\tB07\n23\tC17\tB07\n24\tO5\tB07\n25\tC18\tB06\n26\tO6\tB06\n27\tC19\tB06\n28\tO7\tB06\n29\tC20\tB05\n30\tO8\tB05\n31\tC21\tB02\n32\tO9\tB02\n33\tC22\tB01\n34\tO10\tB01\n"
      }
    ]
  },
  "foscholines": {
    "label": "Fos-cholines (FC12 \u00b7 FC16)",
    "models": [
      {
        "folderName": "FC12_auto_0",
        "topologyName": "FC12_initial.itp",
        "itpText": "; DRAFT SMOKE TEST ONLY: bead types uncalibrated; bonded guesses replaced by ff_inter.\n; Bond lengths / angle centers from SwissParam COG. Initial k: 5000 bonds, 25 angles.\n[ moleculetype ]\nFC12 1\n\n[ atoms ]\n1 C1 1 FC12 B01 1 0 72\n2 C1 1 FC12 B02 2 0 72\n3 C1 1 FC12 B03 3 0 72\n4 Q5 1 FC12 B04 4 0 72\n5 SP1 1 FC12 B05 5 0 54\n6 Q1 1 FC12 B06 6 0 72\n\n[ bonds ]\n1 2 1 0.03832 5000 ; B01_B02\n2 3 1 0.04454 5000 ; B02_B03\n3 4 1 0.03686 5000 ; B03_B04\n4 5 1 0.03078 5000 ; B04_B05\n5 6 1 0.02925 5000 ; B05_B06\n\n[ angles ]\n1 2 3 1 99.4475 25 ; B01_B02_B03\n2 3 4 1 102.8355 25 ; B02_B03_B04\n3 4 5 1 80.2585 25 ; B03_B04_B05\n4 5 6 1 151.0077 25 ; B04_B05_B06\n",
        "coordinateName": "mapped.gro",
        "groText": "Written by MDAnalysis\n    6\n    1FC12   B01    1   3.368   2.527   1.528\n    1FC12   B02    2   2.991   2.753   1.684\n    1FC12   B03    3   2.912   3.170   1.534\n    1FC12   B04    4   2.969   3.478   1.254\n    1FC12   B05    5   2.729   3.484   1.128\n    1FC12   B06    6   2.500   3.354   1.178\n   3.98390   3.98390   2.81704   0.00000   0.00000   0.00000   0.00000   1.99195   1.99195\n",
        "mappingName": "mapping.map",
        "mapText": "[ molecule ]\nLIG1 FC12\n\n[ martini ]\nB01 B02 B03 B04 B05 B06\n\n[ atoms ]\n1\tC\tB01\n2\tC1\tB01\n3\tC2\tB01\n4\tC3\tB01\n5\tC4\tB02\n6\tC5\tB02\n7\tC6\tB02\n8\tC7\tB02\n9\tC8\tB03\n10\tC9\tB03\n11\tC10\tB03\n12\tC11\tB03\n13\tO\tB04\n14\tP\tB04\n15\tO1\tB04\n16\tO2\tB04\n17\tO3\tB05\n18\tC12\tB05\n19\tC13\tB05\n20\tN\tB06\n21\tC14\tB06\n22\tC15\tB06\n23\tC16\tB06\n"
      },
      {
        "folderName": "FC16_auto_0",
        "topologyName": "FC16_initial.itp",
        "itpText": "; DRAFT SMOKE TEST ONLY: bead types uncalibrated; bonded guesses replaced by ff_inter.\n; Bond lengths / angle centers from SwissParam COG. Initial k: 5000 bonds, 25 angles.\n[ moleculetype ]\nFC16 1\n\n[ atoms ]\n1 C1 1 FC16 B01 1 0 72\n2 C1 1 FC16 B02 2 0 72\n3 C1 1 FC16 B03 3 0 72\n4 C1 1 FC16 B04 4 0 72\n5 Q5 1 FC16 B05 5 0 72\n6 SP1 1 FC16 B06 6 0 54\n7 Q1 1 FC16 B07 7 0 72\n\n[ bonds ]\n1 2 1 0.04091 5000 ; B01_B02\n2 3 1 0.04441 5000 ; B02_B03\n3 4 1 0.04632 5000 ; B03_B04\n4 5 1 0.03765 5000 ; B04_B05\n5 6 1 0.03062 5000 ; B05_B06\n6 7 1 0.02618 5000 ; B06_B07\n\n[ angles ]\n1 2 3 1 119.6252 25 ; B01_B02_B03\n2 3 4 1 129.0542 25 ; B02_B03_B04\n3 4 5 1 107.4212 25 ; B03_B04_B05\n4 5 6 1 80.5061 25 ; B04_B05_B06\n5 6 7 1 143.0955 25 ; B05_B06_B07\n",
        "coordinateName": "mapped.gro",
        "groText": "Written by MDAnalysis\n    7\n    1FC16   B01    1   2.322   2.415   1.564\n    1FC16   B02    2   2.664   2.348   1.316\n    1FC16   B03    3   3.052   2.624   1.242\n    1FC16   B04    4   3.319   2.985   1.323\n    1FC16   B05    5   3.439   3.290   1.225\n    1FC16   B06    6   3.596   3.476   1.303\n    1FC16   B07    7   3.653   3.629   1.557\n   3.97847   3.97847   2.81321   0.00000   0.00000   0.00000   0.00000   1.98924   1.98924\n",
        "mappingName": "mapping.map",
        "mapText": "[ molecule ]\nLIG1 FC16\n\n[ martini ]\nB01 B02 B03 B04 B05 B06 B07\n\n[ atoms ]\n1\tC\tB01\n2\tC1\tB01\n3\tC2\tB01\n4\tC3\tB01\n5\tC4\tB02\n6\tC5\tB02\n7\tC6\tB02\n8\tC7\tB02\n9\tC8\tB03\n10\tC9\tB03\n11\tC10\tB03\n12\tC11\tB03\n13\tC12\tB04\n14\tC13\tB04\n15\tC14\tB04\n16\tC15\tB04\n17\tO\tB05\n18\tP\tB05\n19\tO1\tB05\n20\tO2\tB05\n21\tO3\tB06\n22\tC16\tB06\n23\tC17\tB06\n24\tN\tB07\n25\tC18\tB07\n26\tC19\tB07\n27\tC20\tB07\n"
      }
    ]
  }
};
