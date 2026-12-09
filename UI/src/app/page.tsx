import CrawlForm from '@/components/CrawlForm';

export default function Home() {
  return (
    <main className="min-h-screen flex items-center justify-center bg-gray-100 dark:bg-gray-900">
      <div className="bg-white dark:bg-gray-800 p-8 rounded-lg shadow-lg w-full max-w-4xl">
        <h1 className="text-2xl font-bold mb-6 text-center text-gray-900 dark:text-white">
          AI Test Gen Crawler
        </h1>
        <CrawlForm />
      </div>
    </main>
  );
}
