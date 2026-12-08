"""Public model choices use famille.exemple.toml, with fictional private notes only."""
from pathlib import Path

from mia.family import Family
from mia.settings import Patch, apply, view


def test_default_menu_and_opt_in_models_for_everyone(tmp_path):
    (tmp_path / 'projet-jardin.md').write_text('Fictional private notes for a test.')
    family = Family.load(Path(__file__).parents[1] / 'famille.exemple.toml', tmp_path)
    people = [family.person(email) for email in (
        'elio@example.org', 'mika@example.org', 'noe@example.org', 'lina@example.org', 'fictional@example.org')]
    people.append(family.for_user({'managed_defaults': True}))
    for person in people:
        settings = view(family, person, {})
        assert 'mia-ou' in [m['id'] for m in settings['menu']]
        assert all(not m['on'] for m in settings['extra_models'])
    elio = people[0]
    assert 'mao-projet' in elio.extra_models
    assert 'gemma-26b' in elio.extra_models
    assert all('mao-projet' not in p.extra_models for p in people[1:])
    stored = apply(family, elio, {}, Patch(extra_models={'gemma-26b': True}, model='gemma-26b'))
    assert 'gemma-26b' in [m['id'] for m in view(family, elio, stored)['menu']]
    assert view(family, elio, stored)['model'] == 'gemma-26b'
    stored = apply(family, elio, stored, Patch(extra_models={'gemma-26b': False}))
    assert view(family, elio, stored)['model'] == 'mia-ou'
    assert 'mail' not in people[-1].features and 'devis' not in people[-1].features


def test_explicit_saved_model_choices_are_retained(tmp_path):
    family = Family.load(Path(__file__).parents[1] / 'famille.exemple.toml', tmp_path)
    person = family.person('elio@example.org')
    stored = {'extra_models': {'gemma-26b': True}, 'model': 'gemma-26b'}
    settings = view(family, person, stored)
    assert settings['model'] == 'gemma-26b'
    assert 'gemma-26b' in [m['id'] for m in settings['menu']]
    legacy = view(family, person, {'model': 'gemma-26b'})
    assert legacy['model'] == 'gemma-26b'
    assert next(m for m in legacy['extra_models'] if m['id'] == 'gemma-26b')['on'] is True
    switched_off = view(family, person, {'model': 'gemma-26b', 'extra_models': {'gemma-26b': False}})
    assert switched_off['model'] == 'mia-ou'
