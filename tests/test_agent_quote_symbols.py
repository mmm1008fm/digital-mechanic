"""Цитата модели сверяется с фрагментом, где знаки шрифта Symbol и переносы слов приведены к обычному виду."""

from app.agent.tools import clipped
from app.agent.validation import quoted

RAW = "Минимальная частота вращения ко- ленчатого вала холостого хода 850 \uf0b1 50 мин\uf02d1 при 80 \uf0b0С"


def test_symbol_font_glyphs_become_ordinary_signs():
    assert clipped(RAW) == "Минимальная частота вращения ко- ленчатого вала холостого хода 850 ± 50 мин−1 при 80 °С"


def test_quote_with_ordinary_signs_and_joined_word_matches_fragment():
    shown = clipped(RAW)
    assert quoted("частота вращения коленчатого вала холостого хода 850 ± 50", shown)
    assert quoted("частота вращения ко- ленчатого вала холостого хода 850 ± 50", shown)
    assert not quoted("частота вращения коленчатого вала холостого хода 850 ± 60", shown)
