# RCAEval datasets (local cache)

The `rcaeval` experiment reads the log-bearing subsets RE2 and RE3. They are
not redistributed here. Download these six files (4.8 GB) from
https://zenodo.org/records/14590730 into this folder:

    RE2-OB.zip  RE2-SS.zip  RE2-TT.zip  RE3-OB.zip  RE3-SS.zip  RE3-TT.zip

The scripts read the logs straight from the six zip files, so nothing has to be
extracted. `RE2-OB.zip` holds a copy of one run (`checkoutservice_cpu/multi-source-data`
is `checkoutservice_cpu/1`); the scripts skip it, which leaves 360 cases.

The per-case checkpoint and the results are released in
`research/results/rcaeval/`; checking the paper's numbers needs no raw data.
