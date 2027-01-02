/** The owner's badge on a ticket with a rejection comment flagged for them (spec 7.7, 7.9):
 * until they settle it, only they can decide on the ticket. */
export function CommentToReviewTag() {
  return (
    <span
      className="tag comment-to-review"
      title="The classifier couldn't place a rejection comment. Until you settle it, only you can decide."
    >
      Comment to review
    </span>
  );
}
