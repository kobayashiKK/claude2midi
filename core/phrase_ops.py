"""
Operations on PhraseDocuments that don't involve Claude.
"""
from dataclasses import replace

from .phrase_model import PhraseDocument


def merge_bars(old: PhraseDocument, new: PhraseDocument, first_bar: int, last_bar: int) -> PhraseDocument:
    """Take bars first..last from ``new`` and everything else from ``old``.

    Used after a partial revision: even if Claude touched bars it was told to
    leave alone, those bars are restored from the previous version.  Notes are
    assigned to a bar by their onset.
    """
    def inside(bar: int) -> bool:
        return first_bar <= bar <= last_bar

    notes = [n for n in old.notes if not inside(n.bar)] + [n for n in new.notes if inside(n.bar)]
    pedal = [p for p in old.pedal if not inside(p.bar)] + [p for p in new.pedal if inside(p.bar)]
    notes.sort(key=lambda n: (n.bar, n.step, n.pitch))
    pedal.sort(key=lambda p: (p.bar, p.step, p.down))
    return replace(old, plan=new.plan or old.plan, notes=notes, pedal=pedal)
