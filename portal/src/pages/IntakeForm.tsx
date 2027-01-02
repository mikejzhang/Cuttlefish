import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";
import { useNavigate, useSearchParams } from "react-router";

import { api, SubmissionError } from "../api";
import { Field } from "../components/Field";

const REQUEST_TYPE = "bug"; // v1 accepts only bug reports (spec 7.1)

/**
 * The intake form, built from the request type's fields (spec 7.1). Any field can be
 * filled in from the address: the button opens `/new?page_url=…`.
 *
 * The API checks the fields; its errors are shown next to each one.
 */
export function IntakeForm() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [errors, setErrors] = useState<Record<string, string>>({});

  const requestType = useQuery({
    queryKey: ["request-type", REQUEST_TYPE],
    queryFn: () => api.requestType(REQUEST_TYPE),
    staleTime: Infinity,
  });

  const submit = useMutation({
    mutationFn: (form: FormData) => api.fileReport(REQUEST_TYPE, form),
    onSuccess: async (created) => {
      await queryClient.invalidateQueries({ queryKey: ["tickets"] });
      await navigate(`/tickets/${created.id}`);
    },
    onError: (error) => {
      if (error instanceof SubmissionError) {
        setErrors(Object.fromEntries(error.errors.map((e) => [e.field, e.message])));
      }
    },
  });

  if (requestType.isPending) return <p>Loading the form…</p>;
  if (requestType.isError) return <p className="error">Couldn't load the form: {requestType.error.message}</p>;

  function onSubmit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    setErrors({});
    submit.mutate(new FormData(event.currentTarget));
  }

  const otherError = submit.error && !(submit.error instanceof SubmissionError) ? submit.error : null;
  const fieldNames = new Set(requestType.data.fields.map((field) => field.name));
  const unplaced = Object.entries(errors).filter(([field]) => !fieldNames.has(field));

  return (
    <>
      <h1>Report a bug</h1>
      <p className="lede">{requestType.data.description}</p>
      <form className="intake" onSubmit={onSubmit} noValidate>
        {requestType.data.fields.map((field) => (
          <Field key={field.name} field={field} initial={params.get(field.name) ?? ""} error={errors[field.name]} />
        ))}
        {unplaced.map(([field, message]) => (
          <p key={field} className="error" role="alert">
            {message}
          </p>
        ))}
        {otherError && (
          <p className="error" role="alert">
            Couldn't send the report: {otherError.message}
          </p>
        )}
        <button type="submit" disabled={submit.isPending} aria-busy={submit.isPending}>
          {submit.isPending ? "Sending…" : "Send report"}
        </button>
      </form>
    </>
  );
}
