// A stand-in for the browser's EventSource, which jsdom doesn't have. The test setup
// installs it for every test; a test finds the stream its page opened and sends events.

export class FakeEventSource extends EventTarget {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSED = 2;
  static instances: FakeEventSource[] = [];

  readonly url: string;
  readyState = FakeEventSource.OPEN;

  constructor(url: string | URL) {
    super();
    this.url = url.toString();
    FakeEventSource.instances.push(this);
  }

  /** The one stream that is still open, as a page has. */
  static open(): FakeEventSource {
    const open = FakeEventSource.instances.filter((source) => source.readyState !== FakeEventSource.CLOSED);
    const [only, ...others] = open;
    if (!only || others.length) throw new Error(`Expected one open stream, found ${open.length}`);
    return only;
  }

  /** Deliver a server-sent event, as the browser would. */
  emit(type: string, data: unknown, id?: number) {
    this.dispatchEvent(new MessageEvent(type, { data: JSON.stringify(data), lastEventId: id?.toString() ?? "" }));
  }

  /** The server refused or ended the stream for good. */
  fail() {
    this.readyState = FakeEventSource.CLOSED;
    this.dispatchEvent(new Event("error"));
  }

  close() {
    this.readyState = FakeEventSource.CLOSED;
  }
}
