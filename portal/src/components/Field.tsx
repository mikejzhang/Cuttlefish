import type { FieldSpec } from "../api";

const IMAGE_TYPES = "image/png,image/jpeg,image/webp";

/** One field of a report form, built from the request type (spec 7.1), with the API's
 * error for it. Used by the intake form and the resubmission form. */
export function Field({ field, initial, error }: { field: FieldSpec; initial: string; error: string | undefined }) {
  const id = `field-${field.name}`;
  const errorId = `${id}-error`;
  const shared = {
    id,
    name: field.name,
    "aria-invalid": error ? true : undefined,
    "aria-describedby": error ? errorId : undefined,
  };

  return (
    <div className="field">
      <label htmlFor={id}>
        {field.label}
        {!field.required && <span className="optional"> (optional)</span>}
      </label>
      {field.kind === "long_text" && <textarea {...shared} rows={4} defaultValue={initial} />}
      {field.kind === "text" && <input {...shared} type="text" defaultValue={initial} />}
      {field.kind === "image" && (
        <>
          <input {...shared} type="file" accept={IMAGE_TYPES} />
          <p className="hint">Only the app's owner sees images. Avoid showing personal details.</p>
        </>
      )}
      {error && (
        <p id={errorId} className="error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
