"""The one rule for win-loss records on the new pages.

A set counts when it was really played and has a winner. DQs never count, for either
player. Sets that Elo doesn't rate still count: Elo numbers are labelled "rated sets".
"""


def is_dq(score1, score2):
    """The importer stores -1 for a DQ (or a score start.gg didn't have)."""
    return score1 == -1 or score2 == -1


def counts(score1, score2, winner_id, player1_id, player2_id):
    """True when this set belongs in both players' win-loss records."""
    return not is_dq(score1, score2) and winner_id is not None and winner_id in (player1_id, player2_id)


def set_counts(played_set):
    """The same rule for a Set object."""
    s = played_set
    return counts(s.player1_score, s.player2_score, s.winner_id, s.player1_id, s.player2_id)


RULE_TEXT = 'Records count every finished set except DQs.'
