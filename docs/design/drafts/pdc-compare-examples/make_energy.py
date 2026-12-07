import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from pathlib import Path
out = Path(__file__).parent
colours = {'DDM': '#2455b0', 'OG': '#2f7d5b'}
terms = ['Protein – water', 'Protein – detergent', 'Protein – protein']
families = [('DDM · seed 20261201', colours['DDM'], '//'),
            ('DDM · seed 20261203', colours['DDM'], '..'),
            ('OG · seed 20261202', colours['OG'], '')]
totals = np.array([[120, -340, -18], [88, -298, -12], [64, -205, -9]], float)
sds = np.array([[14, 32, 3], [11, 27, 2.5], [9, 22, 2]], float)
fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(8.4, 3.9), dpi=150, gridspec_kw={'width_ratios': [1.45, 1]})
x = np.arange(len(terms))
width = 0.26
for j, (label, colour, hatch) in enumerate(families):
    ax1.bar(x + (j - 1) * width, totals[j], width, yerr=sds[j], capsize=3, color=colour,
            hatch=hatch, edgecolor='white', linewidth=0.6, ecolor='#4a5668', label=label)
ax1.axhline(0, color='#9aa6b6', lw=0.8)
ax1.set_xticks(x)
ax1.set_xticklabels(terms, fontsize=8)
ax1.set_ylabel('total energy (kJ/mol)')
ax1.set_title('Pair totals · mean ± SD of each ensemble', fontsize=9.5, loc='left')
ax1.legend(frameon=False, fontsize=6.8, loc='upper right')
ax1.grid(axis='y', color='#dde3ec', lw=0.7)
ax1.set_axisbelow(True)
for spine in ('top', 'right'):
    ax1.spines[spine].set_visible(False)

lj = np.array([-280, -240, -160], float)
coul = np.array([-60, -58, -45], float)
for j in range(3):
    colour = colours['DDM'] if j < 2 else colours['OG']
    ax2.bar(j - 0.18, lj[j], 0.32, color=colour, alpha=0.9)
    ax2.bar(j + 0.18, coul[j], 0.32, color=colour, alpha=0.45, hatch='//', edgecolor='white')
ax2.axhline(0, color='#9aa6b6', lw=0.8)
ax2.set_xticks(range(3))
ax2.set_xticklabels(['DDM s1', 'DDM s3', 'OG s2'], fontsize=8)
ax2.set_ylabel('protein – detergent (kJ/mol)')
ax2.set_title('LJ (dark) vs Coulomb (light)', fontsize=9.5, loc='left')
ax2.grid(axis='y', color='#dde3ec', lw=0.7)
ax2.set_axisbelow(True)
for spine in ('top', 'right'):
    ax2.spines[spine].set_visible(False)
fig.tight_layout()
fig.savefig(out / 'energy.png')
print('ok')
