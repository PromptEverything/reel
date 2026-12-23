// Windows 10 and later. Rebuild with windows/build-subtitle-ocr.py.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using System.Threading;
using Windows.Foundation;
using System.Web.Script.Serialization;
using Windows.Graphics.Imaging;
using Windows.Media.Ocr;
using Windows.Storage;

internal static class ReelSubtitleOcr {
    private static OcrEngine Recognizer(string language) {
        foreach (var installed in OcrEngine.AvailableRecognizerLanguages) {
            var culture = CultureInfo.GetCultureInfo(installed.LanguageTag);
            if (String.Equals(language, installed.LanguageTag, StringComparison.OrdinalIgnoreCase) ||
                String.Equals(language, culture.TwoLetterISOLanguageName, StringComparison.OrdinalIgnoreCase) ||
                String.Equals(language, culture.ThreeLetterISOLanguageName, StringComparison.OrdinalIgnoreCase))
                return OcrEngine.TryCreateFromLanguage(installed);
        }
        return OcrEngine.TryCreateFromUserProfileLanguages();
    }

    private static T ReadResult<T>(IAsyncOperation<T> operation) {
        using (var completed = new ManualResetEventSlim()) {
            operation.Completed = (sender, state) => completed.Set();
            completed.Wait();
            return operation.GetResults();
        }
    }

    private static void ReadDirectory(string folder, string language) {
        var engine = Recognizer(language);
        if (engine == null)
            throw new InvalidOperationException("Install a Windows OCR language pack to read picture subtitles.");
        var lines = new Dictionary<string, string>();
        foreach (string image in Directory.EnumerateFiles(folder, "*.png")) {
            var file = ReadResult(StorageFile.GetFileFromPathAsync(Path.GetFullPath(image)));
            using (var stream = ReadResult(file.OpenReadAsync())) {
                var decoder = ReadResult(BitmapDecoder.CreateAsync(stream));
                using (var bitmap = ReadResult(decoder.GetSoftwareBitmapAsync(BitmapPixelFormat.Bgra8, BitmapAlphaMode.Premultiplied))) {
                    var result = ReadResult(engine.RecognizeAsync(bitmap));
                    lines[Path.GetFileName(image)] = result.Text;
                }
            }
        }
        Console.OutputEncoding = new UTF8Encoding(false);
        Console.WriteLine(new JavaScriptSerializer { MaxJsonLength = Int32.MaxValue }.Serialize(lines));
    }

    private static int Main(string[] args) {
        try {
            ReadDirectory(args[0], args.Length > 1 ? args[1] : "");
            return 0;
        } catch (Exception error) {
            Console.Error.WriteLine(error.Message);
            return 1;
        }
    }
}
