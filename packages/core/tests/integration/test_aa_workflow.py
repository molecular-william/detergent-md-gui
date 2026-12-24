import json
import os
import shutil

import pytest
from dashboard.execution import devices, workflow
from dashboard.models.molecules import aa as aa_molecules

from tests.harness.support import PROJECT_ROOT


def test_generic_input_dependencies_and_aa_capability(tmp_path):
    source=PROJECT_ROOT/'molecules/Swiss-Param/DDM'
    folder=tmp_path/'Swiss-Param'/'Example'; shutil.copytree(source,folder)
    folder=folder/'results/MMFF'
    original=(folder/'lig1.itp').read_text()
    (folder/'parts').mkdir(); (folder/'parts/body.itp').write_text(original)
    (folder/'lig1.itp').write_text('#include "parts/body.itp"\n')
    snapshot=aa_molecules.selection(tmp_path,'Example',run_type='aa_only')
    # A selection names its folder and files, not their bytes; the include closure is still what it reads, so a
    # traversal is still refused below.
    assert snapshot['inputs']['topology']=='results/MMFF/lig1.itp'
    assert 'sha256' not in snapshot
    assert snapshot['adapter']=='aa-charmm36'
    (folder/'lig1.itp').write_text('#include "../outside.itp"\n')
    with pytest.raises(ValueError,match='include|traversal'):
        aa_molecules.selection(tmp_path,'Example',run_type='aa_only')


def test_aa_preparation_has_only_aa_stages_and_consistent_temperature(tmp_path,monkeypatch):
    from dashboard.execution.adapters import aa
    molecule_root=PROJECT_ROOT/'molecules'
    selected=aa_molecules.selection(molecule_root,'DDM',run_type='aa_only')
    monkeypatch.setattr(devices,'detect',lambda *arguments,**keywords:[{'index':0,'name':'GPU'}])
    monkeypatch.setattr(aa,'tool_metadata',lambda:{'gmx':{'path':'gmx','version_output':'test'}})
    monkeypatch.setattr(aa,'gromacs_flavour',lambda *arguments,**keywords:'mpi')
    aa.prepare_run(tmp_path,molecule_root,selected,{'temperature_k':315,'aa_nvt_ps':1,'aa_npt_ps':1,'aa_production_ps':2,'output_interval_ps':1,'box_nm':4.0})
    data=json.loads((tmp_path/'manifest.json').read_text())
    assert data['run_type']=='aa_only'
    assert len(data['stage_plan'])==7
    assert not (tmp_path/'stages/2_mapping').exists()
    nvt=(tmp_path/'stages/04_nvt/run.mdp').read_text()
    assert 'gen-temp = 315' in nvt and 'ref-t = 315' in nvt
    assert 'gen-seed = 20260917' in nvt
    npt=(tmp_path/'stages/05_npt/run.mdp').read_text()
    assert 'gen-vel = no' in npt and 'continuation = yes' in npt
    minimization=(tmp_path/'stages/03_minimization/run.sh').read_text()
    assert '-gpu_id 0 -nb gpu -pin on' in minimization
    assert '-pme gpu' not in minimization and '-pmefft gpu' not in minimization
    assert '-ntmpi' not in minimization
    for stage in ('04_nvt', '05_npt', '06_production'):
        script=(tmp_path/'stages'/stage/'run.sh').read_text()
        assert '-gpu_id 0 -nb gpu -pin on' in script
        assert '-pme gpu' in script and '-pmefft gpu' in script
        assert '-ntmpi' not in script
    assert workflow.resumable_stages(tmp_path)==[aa.STAGES[0][0]]


def test_thread_mpi_run_scripts_always_state_ntmpi(tmp_path,monkeypatch):
    """A thread-MPI build writes `-ntmpi 1` into every AA dynamics script, even with the default rank count."""
    from dashboard.execution.adapters import aa
    molecule_root=PROJECT_ROOT/'molecules'
    selected=aa_molecules.selection(molecule_root,'DDM',run_type='aa_only')
    monkeypatch.setattr(devices,'detect',lambda *arguments,**keywords:[{'index':0,'name':'GPU'}])
    monkeypatch.setattr(aa,'tool_metadata',lambda:{'gmx':{'path':'gmx','version_output':'test'}})
    monkeypatch.setattr(aa,'gromacs_flavour',lambda *arguments,**keywords:'thread-mpi')
    aa.prepare_run(tmp_path,molecule_root,selected,{'box_nm':4.0})
    for stage in ('03_minimization','04_nvt','05_npt','06_production'):
        script=(tmp_path/'stages'/stage/'run.sh').read_text()
        assert '-ntmpi 1 ' in script, stage


def test_the_configured_thread_mpi_gmx_is_probed_not_an_mpi_build_on_path(tmp_path,monkeypatch):
    """The probe follows workspace/config/tools.json, as the stages do, instead of an MPI build earlier on PATH."""
    from dashboard.execution import tools
    from dashboard.execution.adapters import aa
    thread_dir=tmp_path/'thread'; thread_dir.mkdir()
    fake=thread_dir/'gmx'
    fake.write_text('#!/bin/sh\n'
                    'printf "GROMACS version: 2026.3\\nMPI library:         thread_mpi\\n"\n')
    fake.chmod(0o755)
    mpi_dir=tmp_path/'mpi'; mpi_dir.mkdir()
    decoy=mpi_dir/'gmx'
    decoy.write_text('#!/bin/sh\n'
                     'printf "GROMACS version: 2026.3\\nMPI library:         MPI\\n"\n')
    decoy.chmod(0o755)
    config_path=tmp_path/'tools.json'
    config_path.write_text(json.dumps({'gromacs': str(fake)}))
    monkeypatch.setattr(tools, 'config_file', lambda config=None: config_path)
    monkeypatch.setenv('PATH', str(mpi_dir)+os.pathsep+os.environ['PATH'])
    molecule_root=PROJECT_ROOT/'molecules'
    selected=aa_molecules.selection(molecule_root,'DDM',run_type='aa_only')
    monkeypatch.setattr(devices,'detect',lambda *arguments,**keywords:[{'index':0,'name':'GPU'}])
    monkeypatch.setattr(aa,'tool_metadata',lambda:{'gmx':{'path':'gmx','version_output':'test'}})
    run_dir=tmp_path/'run'; run_dir.mkdir()
    aa.prepare_run(run_dir,molecule_root,selected,{'box_nm':4.0})
    for stage in ('03_minimization','04_nvt','05_npt','06_production'):
        script=(run_dir/'stages'/stage/'run.sh').read_text()
        assert '-ntmpi 1 ' in script, stage


def test_a_run_prepared_without_a_gpu_has_no_gpu_flags(tmp_path,monkeypatch):
    """A host that reports no device writes no device into any generated stage script."""
    from dashboard.execution.adapters import aa
    molecule_root=PROJECT_ROOT/'molecules'
    selected=aa_molecules.selection(molecule_root,'DDM',run_type='aa_only')
    monkeypatch.setattr(devices,'detect',lambda *arguments,**keywords:[])
    monkeypatch.setattr(aa,'tool_metadata',lambda:{'gmx':{'path':'gmx','version_output':'test'}})
    monkeypatch.setattr(aa,'gromacs_flavour',lambda *arguments,**keywords:'mpi')
    aa.prepare_run(tmp_path,molecule_root,selected,{'box_nm':4.0,'mdrun_gpu':1})
    for stage in ('03_minimization','04_nvt','05_npt','06_production'):
        script=(tmp_path/'stages'/stage/'run.sh').read_text()
        for flag in ('-gpu_id','-nb gpu','-pme gpu','-pmefft gpu'):
            assert flag not in script, (stage, flag)


def test_aa_settings_do_not_require_cg_duration():
    from dashboard.execution.adapters import aa
    settings=aa.normalize_settings({'aa_production_ps':100,'output_interval_ps':50})
    assert settings['output_interval_ps']==50
    with pytest.raises(ValueError):aa.normalize_settings({'cg_production_ps':1})
    with pytest.raises(ValueError):aa.normalize_settings({'box_nm':0.5})

