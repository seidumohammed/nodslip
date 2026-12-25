// Phone photos are often larger than the limit. This makes them smaller
// before they are sent. It also drops the place where the photo was taken.
const LONGEST = 2000;

async function smaller(file) {
  const picture = await createImageBitmap(file);
  const scale = Math.min(1, LONGEST / Math.max(picture.width, picture.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(picture.width * scale);
  canvas.height = Math.round(picture.height * scale);
  const paper = canvas.getContext("2d");
  paper.fillStyle = "#fff";
  paper.fillRect(0, 0, canvas.width, canvas.height);
  paper.drawImage(picture, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise((done) => canvas.toBlob(done, "image/jpeg", 0.8));
  const name = file.name.replace(/\.[^.]*$/, "") + ".jpg";
  return new File([blob], name, { type: "image/jpeg" });
}

document.addEventListener("change", async (event) => {
  const field = event.target;
  if (!field.matches("[data-shrink]") || !field.files.length) return;
  const file = field.files[0];
  if (!file.type.startsWith("image/")) return;
  const buttons = field.form.querySelectorAll("button");
  buttons.forEach((button) => (button.disabled = true));
  try {
    const chosen = new DataTransfer();
    chosen.items.add(await smaller(file));
    field.files = chosen.files;
  } catch {
    // Not a picture this browser can read. The server explains it.
  } finally {
    buttons.forEach((button) => (button.disabled = false));
  }
});
