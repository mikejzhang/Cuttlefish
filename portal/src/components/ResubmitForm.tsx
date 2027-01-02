import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";

import { api, SubmissionError, type TicketDetail } from "../api";
import { Field } from "./Field";

/**
 * Edit and resubmit a report after *Needs more info* (spec 7.2). The form is the
 * report's own, filled in with what was sent; a screenshot stays as it was. The ticket
 * keeps its number and is triaged again.
 */
export function ResubmitForm({ ticket }: { ticket: TicketDetail }) {
  const queryClient = useQueryClient();
  const [errors, setErrors] = useState<Record<string, string>>({});
  const requestType = useQuery({
    queryKey: ["request-type", ticket.request_type],
    queryFn: () => api.requestType(ticket.request_type),
    staleTime: Infinity,
  });
  const resubmit = useMutation({
    mutationFn: (form: FormData) => api.resubmit(ticket.id, form),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["tickets"] });
    },
    onError: (error) => {
      if (error instanceof SubmissionError) {
        setErrors(Object.fromEntries(error.errors.map((e) => [e.field, e.message])));
      }
    },
  });

  if (requestType.isPending) return null;
  if (requestType.isError) return <p className="error">Couldn't load the form: {requestType.error.message}</p>;

  function onSubmit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    setErrors({});
    resubmit.mutate(new FormData(event.currentTarget));
  }

  const sent = Object.fromEntries(ticket.fields.map((field) => [field.name, field.value]));
  const fields = requestType.data.fields.filter((field) => field.kind !== "image");
  const names = new Set(fields.map((field) => field.name));
  const unplaced = Object.entries(errors).filter(([field]) => !names.has(field));
  const otherError = resubmit.error && !(resubmit.error instanceof SubmissionError) ? resubmit.error : null;

  return (
    <section aria-labelledby="resubmit-heading">
      <h2 id="resubmit-heading">Add the missing details</h2>
      <p className="lede">Edit your report and send it again. It keeps its number and is checked again.</p>
      <form className="intake" onSubmit={onSubmit} noValidate>
        {fields.map((field) => (
          <Field key={field.name} field={field} initial={sent[field.name] ?? ""} error={errors[field.name]} />
        ))}
        {unplaced.map(([field, message]) => (
          <p key={field} className="error" role="alert">
            {message}
          </p>
        ))}
        {otherError && (
          <p className="error" role="alert">
            Couldn't send it: {otherError.message}
          </p>
        )}
        <button type="submit" disabled={resubmit.isPending} aria-busy={resubmit.isPending}>
          {resubmit.isPending ? "Sending…" : "Send again"}
        </button>
      </form>
    </section>
  );
}
